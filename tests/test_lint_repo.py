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

"""Tests for the repository lint package."""

from __future__ import annotations

import importlib
import json
import pkgutil
import subprocess
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest
import tomlrt
import yaml
from click_extra.testing import CliRunner

from repomatic import lint_repo
from repomatic.bundle import get_data_content
from repomatic.checks import CheckResult
from repomatic.cli.main import repomatic
from repomatic.cli.repo import show_metadata
from repomatic.cloudflare.r2 import ASSETS_MAX_FILE_SIZE
from repomatic.components import COMPONENTS, SyncMode, ToolConfigComponent
from repomatic.config import (
    Config,
    GitignoreConfig,
    LintRepoConfig,
    SyncRunnerImagesConfig,
    WorkflowConfig,
    load_repomatic_config,
)
from repomatic.config import TestMatrixConfig as MatrixConfig  # Hidden from pytest.
from repomatic.deps.pins import Candidate
from repomatic.deps.sync import OPERATIONS_BY_NAME
from repomatic.github.dependabot import ROOT_ACTION_FILES, DependabotConfig
from repomatic.github.gh import GhCommandError
from repomatic.github.labels import (
    LabelConfigError,
    _names_in_labelmaker_config,
    declared_label_names,
    serialize_inline_labels,
)
from repomatic.github.token import PAT_PERMISSION_PROBES
from repomatic.github.workflow_files import WORKFLOW_DIR, load_workflows, path_filters
from repomatic.github.workflow_sync import (
    PathsSpec,
    generate_thin_caller,
    generate_workflow_header,
)
from repomatic.gitignore import any_depth_rule, parse_rules
from repomatic.lint_repo.context import (
    LintContext,
    _resolve_declared_labels,
    documentation_url,
)
from repomatic.lint_repo.pins import (
    BINARY_BUILD_TOOLS,
    check_inline_pins_match_upstream,
    check_manpages_toolchain,
    check_registry_pin_cooldown,
    check_self_pin_cooldown_exemption,
    check_setup_uv_checksum_coverage,
    check_setup_uv_required_version,
    check_setup_uv_version_pin,
)
from repomatic.lint_repo.repo import (
    RELEASE_LIST_LIMIT,
    RELEASE_WORKFLOW,
    check_blame_ignore_revs,
    check_description_matches,
    check_funding_file,
    check_install_guide_downloads,
    check_instructions_file_name,
    check_package_name_vs_repo,
    check_stale_draft_releases,
    check_topics_subset_of_keywords,
    check_undeclared_labels,
    check_website_for_sphinx,
)
from repomatic.lint_repo.roster import (
    REPO_CHECKS,
    RepoCheck,
    repo_check_reference,
    run_repo_lint,
)
from repomatic.lint_repo.settings import (
    REPOSITORY_FEATURES,
    check_branch_ruleset_on_default,
    check_classic_branch_protection,
    check_fork_pr_approval_policy,
    check_immutable_releases,
    check_pat_permissions,
    check_pat_scope,
    check_pull_request_creation_policy,
    check_pypi_trusted_publisher,
    check_repository_features,
    check_secret_scanning,
    check_sha_pinning_required,
    check_tag_protection_rules,
)
from repomatic.lint_repo.site import (
    MAX_REPORTED_DEAD_URLS,
    SIDEBAR_OCTICONS,
    OcticonRegistry,
    check_cloudflare_r2_secrets,
    check_cloudflare_redirects,
    check_oversized_site_files,
    check_pages_redirect_preserved,
    check_sphinx_fragment_links,
    check_title_octicons,
)
from repomatic.lint_repo.tool_config import (
    DEPENDABOT_DECLINED_PATH,
    GITIGNORE_DECLINED_PATH,
    RETIRED_TOOLS,
    RetiredTool,
    check_bootstrap_config_drift,
    check_gitignore_default_rules,
    check_gitleaks_default_rules,
    check_retired_tool_sections,
    check_superseded_dependabot_updates,
    missing_template_entries,
    template_member_name,
)
from repomatic.lint_repo.workflows import (
    PULL_REQUEST_REF_RE,
    RELEASE_ONLY_GATES,
    PullRequestPin,
    ReleaseGate,
    axis_repository,
    check_checkout_token,
    check_metadata_keys,
    check_path_filter_case,
    check_path_filter_matches,
    check_pr_templates,
    check_python_version_consistency,
    check_release_path,
    check_runner_images,
    check_test_matrix_excludes,
    check_test_matrix_pull_requests,
    check_thin_caller_pins,
    check_thin_caller_secrets,
    check_thin_caller_triggers,
    check_workflow_dispatch,
    check_workflow_permissions,
    pull_request_pins,
)
from repomatic.matrix.axes import UNSTABLE_PYTHON_VERSIONS
from repomatic.metadata.core import METADATA_VALUE_OPTIONS
from repomatic.pypi import TrustedPublisher
from repomatic.release.self_pin import cooldown_exemption
from repomatic.tooling.registry import (
    TOOL_REGISTRY,
    ArchiveFormat,
    BinarySpec,
    NpmSpec,
    ToolSpec,
)
from repomatic.upstream import DEFAULT_REPO, INSTALL_GUIDE_PATH
from tests.conftest import (
    PLAN_WITHOUT_RULESETS_403,
    PROJECT_ROOT,
    make_shallow_clone,
    metadata_from_pyproject,
    pat_results,
    requested_metadata_keys,
    run_git,
    seed_commit,
)


@pytest.fixture(autouse=True)
def _undated_registry_pins():
    """Give no release date to any registry pin, as a runner with no network does.

    The `registry-pin-cooldown` check applies to every context, so each test of
    the whole roster asks PyPI and npm about every pin. `_no_real_http` refuses
    the network, but the HTTP cache still answers from the last real run on the
    machine, with real verdicts and megabytes of JSON to parse. A test of the
    check patches the lookup itself, which shadows this stub.
    """
    with patch("repomatic.lint_repo.pins.tool_candidates", return_value=[]):
        yield


def _offline(**fields: Any) -> LintContext:
    """A context whose repository object is already read, so no check reads it.

    :param fields: `LintContext` fields, plus `repo_object`: the object the
        checks read in place of `GET /repos/{repo}`, `None` for an unreadable one.
    """
    repo_object = fields.pop("repo_object", None)
    ctx = LintContext(**fields)
    ctx.__dict__["repo_object"] = repo_object
    return ctx


def _workflows(**texts: str) -> LintContext:
    """A context whose workflow files are *texts*, keyed by stem, and none on disk."""
    ctx = LintContext()
    ctx.__dict__["workflow_texts"] = {
        Path(f".github/workflows/{stem}.yaml"): text for stem, text in texts.items()
    }
    return ctx


def _findings(ctx: LintContext) -> dict[str, list[CheckResult]]:
    """The results `lint-repo` reports on *ctx*, grouped by check name."""
    found: dict[str, list[CheckResult]] = {}
    for check, result in run_repo_lint(ctx):
        found.setdefault(check.name, []).append(result)
    return found


def _fails(ctx: LintContext) -> bool:
    """Whether `lint-repo` exits non-zero on *ctx*."""
    return any(check.fails(result) for check, result in run_repo_lint(ctx))


def _roster_check(name: str) -> RepoCheck:
    """The roster entry called *name*."""
    return next(check for check in REPO_CHECKS if check.name == name)


def test_repo_object_is_read_once():
    """One `GET /repos/{repo}` serves every check reading the repository object."""
    payload = {"homepage": "https://example.com", "description": "A package"}
    ctx = LintContext(repo="owner/repo")
    with patch("repomatic.lint_repo.context.gh_json", return_value=payload) as api:
        assert ctx.repo_object == payload
        assert ctx.repo_object == payload
    api.assert_called_once_with(["api", "repos/owner/repo"], soft=True)


@pytest.mark.parametrize(
    ("repo", "payload"),
    (
        pytest.param(None, {"description": "A package"}, id="no-repository"),
        pytest.param("owner/repo", None, id="unreadable"),
        pytest.param("owner/repo", ["not", "an", "object"], id="not-an-object"),
    ),
)
def test_repo_object_is_none_when_it_cannot_be_read(repo, payload):
    """No repository, or an unreadable answer, reads as an absent object."""
    ctx = LintContext(repo=repo)
    with patch("repomatic.lint_repo.context.gh_json", return_value=payload):
        assert ctx.repo_object is None


def test_slug_refuses_a_context_without_a_repository():
    """A check reading the API through an ungated context fails loudly."""
    with pytest.raises(ValueError, match="no repository is named"):
        _ = LintContext().slug


def test_rulesets_are_read_once():
    """The two ruleset checks share one read of the rulesets API."""
    rulesets = [{"name": "main", "target": "branch", "enforcement": "active"}]
    ctx = LintContext(repo="owner/repo")
    with patch("repomatic.lint_repo.context.gh_json", return_value=rulesets) as api:
        check_tag_protection_rules(ctx)
        check_branch_ruleset_on_default(ctx)
    api.assert_called_once()


@pytest.mark.parametrize(
    ("answer", "rulesets", "need_upgrade"),
    (
        pytest.param([{"name": "main"}], [{"name": "main"}], False, id="read"),
        pytest.param(
            GhCommandError(PLAN_WITHOUT_RULESETS_403),
            None,
            True,
            id="plan-without-rulesets",
        ),
        pytest.param(
            GhCommandError(
                "gh: Resource not accessible by personal access token (HTTP 403)"
            ),
            None,
            False,
            id="missing-permission",
        ),
    ),
)
def test_rulesets_need_upgrade(answer, rulesets, need_upgrade):
    """Only the plan's own `403` reads as a plan without rulesets."""
    effect = (
        {"side_effect": answer}
        if isinstance(answer, Exception)
        else {"return_value": answer}
    )
    for first in ("rulesets", "rulesets_need_upgrade"):
        ctx = LintContext(repo="owner/repo")
        with patch("repomatic.lint_repo.context.gh_json", **effect) as api:
            getattr(ctx, first)
            assert ctx.rulesets == rulesets
            assert ctx.rulesets_need_upgrade is need_upgrade
        api.assert_called_once()


@pytest.mark.parametrize(
    ("repo_object", "is_private"),
    (
        pytest.param({"private": True}, True, id="private"),
        pytest.param({"private": False}, False, id="public"),
        pytest.param(None, False, id="unreadable"),
    ),
)
def test_is_private(repo_object, is_private):
    """Read the visibility off the repository object; unknown reads as public."""
    assert _offline(repo="owner/repo", repo_object=repo_object).is_private is is_private


@pytest.mark.parametrize("name", ("fork-pr-approval-policy", "secret-scanning"))
@pytest.mark.parametrize(
    ("repo_object", "applies"),
    (
        pytest.param({"private": True}, False, id="private"),
        pytest.param({"private": False}, True, id="public"),
    ),
)
def test_public_only_check_skips_a_private_repository(name, repo_object, applies):
    """A check of a setting a private repository cannot have stays out of it.

    The fork PR approval endpoint answers `422 Fork PR approval is not allowed
    for private repositories`, which the check would report as a token problem.
    Secret Protection on a private repository needs a paid license.
    """
    ctx = _offline(repo="owner/repo", repo_object=repo_object)
    assert _roster_check(name).applies(ctx) is applies


def test_names_match():
    """No warning when names match."""
    result = check_package_name_vs_repo(
        LintContext(package_name="my-package", repo_name="my-package")
    )
    assert result.passed is True
    assert "matches" in result.message


def test_names_differ():
    """Warning when names differ."""
    result = check_package_name_vs_repo(
        LintContext(package_name="my-package", repo_name="my-repo")
    )
    assert result.passed is False
    assert "differs" in result.message
    assert "my-package" in result.message
    assert "my-repo" in result.message


def test_sphinx_with_website():
    """No warning when Sphinx project has website."""
    result = check_website_for_sphinx(
        _offline(
            repo="owner/repo", repo_object={"homepage": "https://docs.example.com"}
        )
    )
    assert result.passed is True
    assert "https://docs.example.com" in result.message


@pytest.mark.parametrize("homepage", (None, ""))
def test_sphinx_without_website(homepage):
    """Warning when Sphinx project has no website, whatever GitHub stores for none."""
    result = check_website_for_sphinx(
        _offline(repo="owner/repo", repo_object={"homepage": homepage})
    )
    assert result.passed is False
    assert "Sphinx" in result.message
    assert "not set" in result.message


def test_sphinx_website_unreadable_repository():
    """An unreadable repository object skips, rather than reporting no website."""
    result = check_website_for_sphinx(_offline(repo="owner/repo", repo_object=None))
    assert result.passed is None
    assert "skipped" in result.message


@pytest.mark.parametrize(
    ("project_urls", "expected"),
    (
        (None, None),
        ({}, None),
        ({"Homepage": "https://papaya.example"}, None),
        (
            {"Documentation": "https://docs.papaya.example"},
            "https://docs.papaya.example",
        ),
        # PEP 621 fixes neither the case nor the wording of the key.
        (
            {"documentation": "https://docs.papaya.example"},
            "https://docs.papaya.example",
        ),
        ({"DOCS": "https://docs.papaya.example"}, "https://docs.papaya.example"),
        # `Documentation` outranks `Docs` when a project declares both.
        (
            {"Docs": "https://kiwi.example", "Documentation": "https://papaya.example"},
            "https://papaya.example",
        ),
        # An empty value is not a declaration.
        (
            {"Documentation": "  ", "Docs": "https://papaya.example"},
            "https://papaya.example",
        ),
    ),
)
def test_documentation_url(project_urls, expected):
    """Resolve the documentation site a project declares in `[project.urls]`."""
    assert documentation_url(project_urls) == expected


@pytest.mark.parametrize(
    ("homepage_url", "docs_url"),
    (
        # GitHub stores the trailing slash a browser appends, while
        # `[project.urls]` is usually written without one.
        ("https://papaya.example/", "https://papaya.example"),
        ("https://papaya.example", "https://papaya.example/"),
        ("https://kiwi.github.io/papaya/", "https://kiwi.github.io/papaya"),
        # Scheme and host are case-insensitive per RFC 3986.
        ("HTTPS://Papaya.Example", "https://papaya.example"),
    ),
)
def test_sphinx_website_matches_docs_url(homepage_url, docs_url):
    """Pass when the website field and the declared docs URL name one address."""
    result = check_website_for_sphinx(
        _offline(
            repo="owner/repo", docs_url=docs_url, repo_object={"homepage": homepage_url}
        )
    )
    assert result.passed is True
    assert "matches" in result.message


@pytest.mark.parametrize(
    ("homepage_url", "docs_url"),
    (
        # The move this check exists to catch: the documentation gained a
        # domain and the sidebar kept pointing at the origin it left.
        ("https://kiwi.github.io/papaya", "https://papaya.example"),
        # A path's case is significant, unlike a host's.
        ("https://papaya.example/Docs", "https://papaya.example/docs"),
        # Two origins, not one.
        ("http://papaya.example", "https://papaya.example"),
        ("https://papaya.example/docs", "https://papaya.example/manual"),
    ),
)
def test_sphinx_website_differs_from_docs_url(homepage_url, docs_url):
    """Fail when the website field names something other than the docs URL."""
    result = check_website_for_sphinx(
        _offline(
            repo="owner/repo", docs_url=docs_url, repo_object={"homepage": homepage_url}
        )
    )
    assert result.passed is False
    assert homepage_url in result.message
    assert docs_url in result.message


def test_sphinx_website_without_declared_docs_url():
    """Keep the presence-only check when the project declares no docs URL."""
    result = check_website_for_sphinx(
        _offline(
            repo="owner/repo", repo_object={"homepage": "https://kiwi.github.io/papaya"}
        )
    )
    assert result.passed is True
    assert "is set" in result.message


def test_descriptions_match():
    """No error when descriptions match."""
    result = check_description_matches(
        _offline(
            repo="owner/repo",
            project_description="A cool package",
            repo_object={"description": "A cool package"},
        )
    )
    assert result.passed is True
    assert "matches" in result.message


@pytest.mark.parametrize("description", ("Different description", None))
def test_descriptions_differ(description):
    """Error when descriptions differ, an empty repository description included."""
    result = check_description_matches(
        _offline(
            repo="owner/repo",
            project_description="A cool package",
            repo_object={"description": description},
        )
    )
    assert result.passed is False
    assert "!=" in result.message


def test_description_unreadable_repository():
    """An unreadable repository object skips, never fails a fatal check."""
    result = check_description_matches(
        _offline(repo="owner/repo", project_description="A cool package")
    )
    assert result.passed is None
    assert "skipped" in result.message


@pytest.mark.parametrize(
    "name",
    (
        "website-for-sphinx",
        "description-matches",
        "topics-subset-of-keywords",
        "repository-features",
    ),
)
def test_repository_object_checks_need_a_repository(name):
    """A check reading the repository object never runs without a repository.

    Without the gate, the description check would compare the project's
    description against nothing and fail, fatally, on every local run naming
    no repository.
    """
    fields: dict[str, Any] = {
        "is_sphinx": True,
        "project_description": "A cool package",
        "keywords": ["fig"],
    }
    check = _roster_check(name)
    assert not check.applies(LintContext(**fields))
    assert check.applies(LintContext(repo="owner/repo", **fields))


def test_all_checks_pass():
    """No check fails the run when the repository matches the project."""
    ctx = _offline(
        package_name="my-package",
        repo_name="my-package",
        is_sphinx=True,
        project_description="A cool package",
        repo="owner/repo",
        repo_object={
            "homepage": "https://example.com",
            "description": "A cool package",
        },
    )
    assert not _fails(ctx)


def test_description_mismatch():
    """A description mismatch fails the run."""
    ctx = _offline(
        project_description="A cool package",
        repo="owner/repo",
        repo_object={"homepage": None, "description": "Different description"},
    )
    assert _fails(ctx)
    (result,) = _findings(ctx)["description-matches"]
    assert result.passed is False
    assert _roster_check("description-matches").fatal


def test_package_name_warning():
    """A package name mismatch warns, and the run still passes."""
    ctx = LintContext(package_name="my-package", repo_name="different-repo")
    assert not _fails(ctx)
    (result,) = _findings(ctx)["package-name-vs-repo"]
    assert result.passed is False


def test_website_warning():
    """A missing website warns, and the run still passes."""
    ctx = _offline(
        is_sphinx=True,
        repo="owner/repo",
        repo_object={"homepage": None, "description": None},
    )
    assert not _fails(ctx)
    (result,) = _findings(ctx)["website-for-sphinx"]
    assert result.passed is False


def test_website_docs_url_mismatch_warning():
    """A website field pointing away from the docs URL warns without failing."""
    ctx = _offline(
        is_sphinx=True,
        docs_url="https://papaya.example",
        repo="owner/repo",
        repo_object={"homepage": "https://kiwi.github.io/papaya", "description": None},
    )
    assert not _fails(ctx)
    (result,) = _findings(ctx)["website-for-sphinx"]
    assert result.passed is False
    assert "https://papaya.example" in result.message


@pytest.mark.parametrize(
    ("unsubscribe_active", "has_notifications_pat", "expected"),
    (
        (False, False, None),
        (True, False, False),
        (True, True, True),
    ),
)
def test_notifications_pat_check(unsubscribe_active, has_notifications_pat, expected):
    """The notifications PAT check only fires when the workflow is opted in."""
    ctx = LintContext(
        config=Config(notification_unsubscribe=unsubscribe_active),
        has_notifications_pat=has_notifications_pat,
    )
    assert not _fails(ctx)
    found = _findings(ctx).get("notifications-pat-secret", [])
    expected_passed = [] if expected is None else [expected]
    assert [result.passed for result in found] == expected_passed


@pytest.mark.parametrize(
    ("nuitka_active", "has_virustotal_key", "expected"),
    (
        (False, False, None),
        (True, False, False),
        (True, True, True),
    ),
)
def test_virustotal_secret_check(nuitka_active, has_virustotal_key, expected):
    """The VirusTotal key check only fires when Nuitka compiles release binaries."""
    ctx = LintContext(
        config=Config(),
        nuitka_active=nuitka_active,
        has_virustotal_key=has_virustotal_key,
    )
    assert not _fails(ctx)
    found = _findings(ctx).get("virustotal-secret", [])
    expected_passed = [] if expected is None else [expected]
    assert [result.passed for result in found] == expected_passed


@pytest.mark.parametrize(
    ("site_deploy", "is_sphinx", "has_token", "expected"),
    (
        pytest.param("github-pages", True, False, None, id="other-target-silent"),
        pytest.param(
            "cloudflare-workers",
            True,
            False,
            "CLOUDFLARE_API_TOKEN not configured",
            id="no-token",
        ),
        pytest.param(
            "cloudflare-workers",
            # No Sphinx at all: a site built by the repository's own workflow
            # (a Pelican blog, a hand-rolled tree) needs the same credential,
            # so declaring the target is the whole opt-in.
            False,
            False,
            "CLOUDFLARE_API_TOKEN not configured",
            id="non-sphinx-site-still-checked",
        ),
        pytest.param(
            "cloudflare-workers",
            True,
            True,
            "CLOUDFLARE_API_TOKEN is configured, and the account resolves",
            id="token-alone-is-enough",
        ),
    ),
)
def test_cloudflare_secrets_check(site_deploy, is_sphinx, has_token, expected):
    """The token is the whole of the credential.

    The account resolves from it at run time, or from the
    `CLOUDFLARE_ACCOUNT_ID` variable, so no second identifier is asked for or
    reported on.
    """
    ctx = LintContext(
        config=Config(site_deploy=site_deploy),
        is_sphinx=is_sphinx,
        has_cloudflare_api_token=has_token,
    )
    assert not _fails(ctx)
    found = _findings(ctx).get("cloudflare-secrets", [])
    if expected is None:
        assert found == []
    else:
        (result,) = found
        assert expected in result.message


def _r2_config(bucket: str) -> Config:
    """A Cloudflare Workers configuration declaring *bucket*, or no bucket at all."""
    return Config(
        site_deploy="cloudflare-workers",
        site_cloudflare_r2_bucket=bucket,
        site_cloudflare_r2_domain="files.example.com" if bucket else "",
    )


@pytest.mark.parametrize(
    ("bucket", "applies"),
    (
        pytest.param("", False, id="no-bucket-reads-no-key"),
        pytest.param("papaya-files", True, id="bucket-needs-its-keys"),
    ),
)
def test_cloudflare_r2_secrets_follow_the_declared_bucket(bucket, applies):
    """Without a bucket the deploy drops oversized files by design, reading no key."""
    check = _roster_check("cloudflare-r2-secrets")
    assert check.applies(LintContext(config=_r2_config(bucket))) is applies


@pytest.mark.parametrize(
    ("has_keys", "passed", "fragment"),
    (
        pytest.param(False, False, "the deploy drops every file", id="missing"),
        pytest.param(True, True, "are configured", id="configured"),
    ),
)
def test_cloudflare_r2_secrets(has_keys, passed, fragment):
    ctx = LintContext(
        config=_r2_config("papaya-files"), has_cloudflare_r2_keys=has_keys
    )
    result = check_cloudflare_r2_secrets(ctx)
    assert result.passed is passed
    assert fragment in result.message


@pytest.mark.parametrize(
    ("big", "bucket", "passed", "fragment"),
    (
        pytest.param(False, "", True, "No tracked file", id="nothing-oversized"),
        pytest.param(
            True, "", False, "The Cloudflare deploy drops any", id="no-bucket-warns"
        ),
        pytest.param(True, "papaya-files", True, "move to R2", id="bucket-serves"),
    ),
)
def test_oversized_site_files(tmp_path, big, bucket, passed, fragment):
    """Warn about a tracked file the deploy would drop, unless R2 takes it."""
    files = []
    if big:
        atlas = tmp_path / "atlas.zip"
        with atlas.open("wb") as stream:
            stream.truncate(ASSETS_MAX_FILE_SIZE + 1)
        files.append(atlas)
    ctx = LintContext(config=_r2_config(bucket))
    # Seed the cached inventory: the check must not walk this repository.
    ctx.__dict__["oversized_files"] = files
    result = check_oversized_site_files(ctx)
    assert result.passed is passed
    assert fragment in result.message


@pytest.mark.parametrize(
    ("site_deploy", "probed"),
    (
        pytest.param("github-pages", True, id="github-pages-probes"),
        pytest.param("cloudflare-workers", False, id="cloudflare-workers-skips"),
    ),
)
def test_pages_deployment_source_follows_the_deploy_target(site_deploy, probed):
    """The Pages source check is skipped for a project that deploys elsewhere.

    `GET /repos/{repo}/pages` answers `404` for a repository that never
    enabled Pages, which the check reads as indeterminate. Reported against a
    Cloudflare-hosted project that is a permanent skip line about a setting
    nobody will ever change.
    """
    check = _roster_check("pages-deployment-source")
    ctx = LintContext(
        config=Config(site_deploy=site_deploy), is_sphinx=True, repo="orchard/papaya"
    )
    assert check.applies(ctx) is probed


@pytest.mark.parametrize(
    ("pages", "history", "docs_url", "passed", "fragment"),
    (
        pytest.param(
            {"cname": "repomatic.net"},
            None,
            "https://repomatic.net",
            True,
            "redirect to repomatic.net",
            id="custom-domain-matches",
        ),
        pytest.param(
            {"cname": "REPOMATIC.NET"},
            None,
            "https://repomatic.net/",
            True,
            "redirect to repomatic.net",
            id="case-insensitive",
        ),
        pytest.param(
            {"cname": None},
            None,
            "https://repomatic.net",
            False,
            "carries no custom domain",
            id="no-custom-domain-serves-a-stale-copy",
        ),
        pytest.param(
            {"cname": "old.example.com"},
            None,
            "https://repomatic.net",
            False,
            "redirects to old.example.com while",
            id="custom-domain-points-elsewhere",
        ),
        pytest.param(
            None,
            [{"id": 1}],
            "https://repomatic.net",
            False,
            "now answers 404",
            id="pages-disabled-after-publishing",
        ),
        pytest.param(
            None,
            [],
            "https://repomatic.net",
            None,
            "never published to GitHub Pages",
            id="pages-never-enabled",
        ),
        pytest.param(
            {"cname": "repomatic.net"},
            None,
            "https://kdeldycke.github.io/repomatic",
            False,
            "still documents kdeldycke.github.io",
            id="declared-url-not-moved-yet",
        ),
        pytest.param(
            None,
            None,
            None,
            None,
            "no documentation URL declared",
            id="nothing-declared",
        ),
    ),
)
def test_pages_redirect_preserved(pages, history, docs_url, passed, fragment):
    """The old `github.io` space must keep redirecting after a move.

    Disabling Pages is the unrecoverable mistake: it deletes the redirect and
    every historical link with it, silently, because nothing inside the
    repository changes. Leaving the custom domain unset is the quieter one,
    where the old host serves a copy that stops being rebuilt the moment the
    deploy job is gated off.
    """
    ctx = LintContext(repo="kdeldycke/repomatic", docs_url=docs_url)
    with patch("repomatic.lint_repo.site.gh_json") as api:
        api.side_effect = [pages, history]
        result = check_pages_redirect_preserved(ctx)
    assert result.passed is passed
    assert fragment in result.message


def test_pages_redirect_check_follows_the_deploy_target():
    """Only a repository that moved away is asked to keep redirecting."""
    check = _roster_check("pages-redirect-preserved")
    cloudflare = Config(site_deploy="cloudflare-workers")
    assert check.applies(LintContext(repo="kdeldycke/repomatic", config=cloudflare))
    assert not check.applies(
        LintContext(
            repo="kdeldycke/repomatic", config=Config(site_deploy="github-pages")
        )
    )
    # Without a repository there is no Pages API to ask.
    assert not check.applies(LintContext(config=cloudflare))


def test_pages_redirect_check_skips_a_site_under_a_path_prefix():
    """A custom domain redirects the old URLs to the root of its host.

    The site is under a folder of that host, so no custom domain can keep the
    old URLs alive, and the advice to set one would be wrong.
    """
    ctx = LintContext(
        repo="orchard/papaya",
        docs_url="https://example.com/app/",
        config=Config(site_deploy="cloudflare-workers", site_path_prefix="app"),
    )
    with patch("repomatic.lint_repo.site.gh_json") as api:
        result = check_pages_redirect_preserved(ctx)
    assert result.passed is None
    assert "served under /app/" in result.message
    api.assert_not_called()


def _lock_with(tmp_path: Path, *packages: tuple[str, str]) -> Path:
    """A minimal `uv.lock` holding one `[[package]]` entry per name/version pair."""
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "version = 1\n"
        + "".join(
            f'\n[[package]]\nname = "{name}"\nversion = "{version}"\n'
            for name, version in packages
        ),
        encoding="UTF-8",
    )
    return lock


MANPAGES_CONTEXT = LintContext(config=Config(manpages_script="basket.cli:basket"))
"""A project opting into man pages, whose lockfile each test writes."""


@pytest.mark.parametrize(
    ("version", "passed"),
    (
        # 8.9.1 is the release the manpages job broke on: `wrap --man` stopped
        # writing roff in 9.0.0.
        ("8.9.1", False),
        ("9.0.0", True),
        ("9.1.0", True),
        ("10.0.0.dev1", True),
    ),
)
def test_manpages_toolchain_reads_the_locked_click_extra(
    tmp_path, monkeypatch, version, passed
):
    """The floor is checked against `uv.lock`, which the job installs from."""
    monkeypatch.chdir(tmp_path)
    _lock_with(tmp_path, ("click-extra", version), ("cherry", "1.0"))
    result = check_manpages_toolchain(MANPAGES_CONTEXT)
    assert result.passed is passed
    assert version in result.message


def test_manpages_toolchain_matches_a_non_canonical_lock_name(tmp_path, monkeypatch):
    """A lock spelling the package `Click_Extra` names the same project."""
    monkeypatch.chdir(tmp_path)
    _lock_with(tmp_path, ("Click_Extra", "9.0.0"))
    assert check_manpages_toolchain(MANPAGES_CONTEXT).passed is True


@pytest.mark.parametrize("packages", ((), (("cherry", "1.0"),)))
def test_manpages_toolchain_is_indeterminate_without_click_extra(
    tmp_path, monkeypatch, packages
):
    """A lock that never mentions click-extra answers neither pass nor fail."""
    monkeypatch.chdir(tmp_path)
    _lock_with(tmp_path, *packages)
    assert check_manpages_toolchain(MANPAGES_CONTEXT).passed is None


def test_manpages_toolchain_is_indeterminate_without_a_lock(tmp_path, monkeypatch):
    """A project with no lockfile is reported as unknown, not broken."""
    monkeypatch.chdir(tmp_path)
    result = check_manpages_toolchain(MANPAGES_CONTEXT)
    assert result.passed is None
    assert "missing" in result.message


def test_manpages_toolchain_only_applies_to_an_opted_in_project():
    """The roster entry stays silent until `manpages.script` is set."""
    check = _roster_check("manpages-toolchain")
    assert check.applies(LintContext()) is False
    assert check.applies(MANPAGES_CONTEXT) is True


BOOTSTRAP_CONFIGS = SyncMode.BOOTSTRAP.components()
"""Every tool config `init` seeds once and never revisits."""


def _tools(
    tool_table: Mapping[str, Any], lint_repo: LintRepoConfig | None = None
) -> LintContext:
    """A context holding *tool_table* as `[tool]`, and *lint_repo* as its record."""
    config = Config() if lint_repo is None else Config(lint_repo=lint_repo)
    return LintContext(config=config, tool_table=tool_table)


def _template_carries(template: Mapping, path: str, member: str | None) -> bool:
    """Whether a bundled template holds the entry a placeholder declaration names."""
    node = template
    for part in path.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return False
        node = node[part]
    return True if member is None else member in node


@pytest.mark.parametrize(
    ("template", "local", "expected"),
    (
        pytest.param({"basket": 1}, {}, (("basket", None),), id="missing-key"),
        pytest.param({"basket": 1}, {"basket": 2}, (), id="own-scalar-kept"),
        pytest.param({}, {"basket": 1}, (), id="local-only-key-kept"),
        pytest.param(
            {"fruits": ["apple", "pear"]},
            {"fruits": ["pear"]},
            (("fruits", "apple"),),
            id="missing-list-member",
        ),
        pytest.param(
            {"fruits": ["apple"]},
            {"fruits": ["apple", "plum"]},
            (),
            id="local-only-member-kept",
        ),
        pytest.param(
            {"basket": {"fruits": ["apple"], "weight": 3}},
            {"basket": {"fruits": []}},
            (("basket.fruits", "apple"), ("basket.weight", None)),
            id="nested-table",
        ),
        pytest.param(
            {"crates": [{"fruit": "apple", "ripe": True}]},
            {"crates": [{"fruit": "pear", "ripe": True}]},
            (("crates", '{ fruit = "apple", ripe = true }'),),
            id="missing-table-member",
        ),
        pytest.param(
            {"crates": [{"fruit": "apple", "ripe": True}]},
            {"crates": [{"ripe": True, "fruit": "apple"}]},
            (),
            id="table-member-in-another-key-order",
        ),
    ),
)
def test_missing_template_entries(template, local, expected):
    """Only absence is drift: a tuned value and a local addition are not."""
    assert tuple(missing_template_entries(template, local)) == expected


@pytest.mark.parametrize(
    ("member", "expected"),
    (
        pytest.param("apple", "apple", id="string"),
        pytest.param(3, "3", id="number"),
        pytest.param(
            {"fruit": "apple", "crates": ["north", "south"], "ripe": True},
            '{ fruit = "apple", crates = ["north", "south"], ripe = true }',
            id="table",
        ),
    ),
)
def test_template_member_name(member, expected):
    """A scalar is its own name, and a table is named by its inline TOML."""
    assert template_member_name(member) == expected


@pytest.mark.parametrize("comp", BOOTSTRAP_CONFIGS, ids=lambda c: c.name)
def test_bootstrap_config_drift_passes_on_its_own_template(comp):
    """A section holding the bundle verbatim is missing nothing."""
    local = tomlrt.loads(get_data_content(comp.source_file))
    results = tuple(check_bootstrap_config_drift(_tools({comp.tool_name: local})))
    assert [result.passed for result in results] == [True]


@pytest.mark.parametrize("comp", BOOTSTRAP_CONFIGS, ids=lambda c: c.name)
def test_bootstrap_config_drift_reports_a_dropped_entry(comp):
    """A knob the template gained after seeding reaches nobody on its own.

    `kdeldycke/dotfiles` carried a `[tool.ruff]` seeded before the bundle
    added `D301` to `lint.ignore`. `init` never revisits a BOOTSTRAP section,
    so the rule stayed absent with nothing reporting it.
    """
    local = tomlrt.loads(get_data_content(comp.source_file))
    dropped = next(iter(local))
    del local[dropped]
    results = tuple(check_bootstrap_config_drift(_tools({comp.tool_name: local})))
    assert [result.passed for result in results] == [False]
    assert f"`{dropped}`" in results[0].message


def test_bootstrap_config_drift_keeps_a_customized_placeholder():
    """`--cov=.` names the project's own package, so its absence is not drift."""
    local = tomlrt.loads(get_data_content("pytest.toml"))
    local["addopts"].remove("--cov=.")
    results = tuple(check_bootstrap_config_drift(_tools({"pytest": local})))
    assert [result.passed for result in results] == [True]


def test_bootstrap_config_drift_reads_the_pytest_legacy_table():
    """A section kept under `ini_options` is measured there, not reported empty.

    pytest refuses a file carrying both `[tool.pytest]` keys and
    `[tool.pytest.ini_options]`, so reporting the template's keys as missing from
    `[tool.pytest]` would prescribe a configuration pytest rejects.
    """
    legacy = tomlrt.loads(get_data_content("pytest.toml"))
    results = tuple(
        check_bootstrap_config_drift(_tools({"pytest": {"ini_options": legacy}}))
    )
    assert [result.passed for result in results] == [True]

    del legacy["xfail_strict"]
    results = tuple(
        check_bootstrap_config_drift(_tools({"pytest": {"ini_options": legacy}}))
    )
    assert [result.passed for result in results] == [False]
    assert results[0].message.startswith("[tool.pytest.ini_options] does not carry")
    assert "`xfail_strict`" in results[0].message


def _template_leaves(
    table: Mapping, keys: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], object]]:
    """Yield each key of a template, then each member of a list it holds."""
    for key, value in table.items():
        if isinstance(value, Mapping):
            yield from _template_leaves(value, (*keys, key))
            continue
        yield (*keys, key), None
        if isinstance(value, list):
            for member in value:
                yield (*keys, key), member


def test_template_table_member_names_write_the_member():
    """The name of a table must be TOML that writes that same table.

    The name is what a maintainer pastes into the section. A name that parsed
    to anything else would have them copy an entry the template does not hold,
    and the warning would stay.
    """
    tables = [
        (comp.source_file, member)
        for comp in BOOTSTRAP_CONFIGS
        for _, member in _template_leaves(
            tomlrt.loads(get_data_content(comp.source_file))
        )
        if isinstance(member, Mapping)
    ]
    # A sample keeps the round trip exercised whether or not a seeded template
    # holds a table in a list.
    tables.append((
        "sample",
        {"name": "orchard", "fruits": ["mango", "papaya"], "ripe": True},
    ))
    for source, member in tables:
        name = template_member_name(member)
        assert tomlrt.loads(f"member = {name}")["member"] == member, (
            f"{source}: {name!r} does not write the table it names."
        )


def _reportable_entries() -> Iterator:
    """Every entry of a seeded template whose absence `lint-repo` reports."""
    for comp in BOOTSTRAP_CONFIGS:
        template = tomlrt.loads(get_data_content(comp.source_file))
        for position, (keys, raw) in enumerate(_template_leaves(template)):
            member = None if raw is None else template_member_name(raw)
            path = ".".join(keys)
            if (path, member) in comp.customizable_entries:
                continue
            kind = "key" if member is None else "member"
            yield pytest.param(
                comp, keys, member, id=f"{comp.name}:{path}:{kind}{position}"
            )


def _declining(*leaf: str) -> LintRepoConfig:
    """Build the table that declines the one entry at `leaf`, for a fixed reason."""
    declined: dict | str = "Orchard closed."
    for key in reversed(leaf):
        declined = {key: declined}
    assert isinstance(declined, dict)
    return LintRepoConfig(declined=declined)


@pytest.mark.parametrize(("comp", "keys", "member"), tuple(_reportable_entries()))
def test_bootstrap_config_drift_declines_any_reportable_entry(comp, keys, member):
    """Every entry the check reports can be declined, at its path in the section.

    A missing key and a missing list member are named the way the tool's own
    section names them, so no entry needs a syntax of its own.
    """
    local = tomlrt.loads(get_data_content(comp.source_file))
    parent = local
    for key in keys[:-1]:
        parent = parent[key]
    if member is None:
        del parent[keys[-1]]
    else:
        members = parent[keys[-1]]
        members.remove(next(m for m in members if template_member_name(m) == member))

    # The control: without the record, the absence is a warning.
    results = tuple(check_bootstrap_config_drift(_tools({comp.tool_name: local})))
    assert [result.passed for result in results] == [False]

    leaf = (
        (comp.tool_name, *keys) if member is None else (comp.tool_name, *keys, member)
    )
    results = tuple(
        check_bootstrap_config_drift(_tools({comp.tool_name: local}, _declining(*leaf)))
    )
    assert [result.passed for result in results] == [None, True]
    assert results[0].message.startswith(f"[{comp.tool_section}] declines `")
    assert results[0].message.endswith(": Orchard closed.")
    assert "every other entry" in results[1].message


def test_bootstrap_config_drift_keeps_reporting_the_siblings_of_a_declined_member():
    """Declining one member of a list says nothing about the others."""
    local = tomlrt.loads(get_data_content("pytest.toml"))
    local["addopts"].remove("--numprocesses=logical")
    local["addopts"].remove("--cov-report=term")
    results = tuple(
        check_bootstrap_config_drift(
            _tools(
                {"pytest": local},
                _declining("pytest", "addopts", "--numprocesses=logical"),
            )
        )
    )
    assert [result.passed for result in results] == [None, False]
    assert '"--cov-report=term"' in results[1].message
    assert '"--numprocesses=logical"' not in results[1].message


def test_bootstrap_config_drift_declines_an_entry_of_the_pytest_legacy_table():
    """An entry is named below the tool, wherever the section keeps its keys."""
    legacy = tomlrt.loads(get_data_content("pytest.toml"))
    del legacy["xfail_strict"]
    results = tuple(
        check_bootstrap_config_drift(
            _tools(
                {"pytest": {"ini_options": legacy}},
                _declining("pytest", "xfail_strict"),
            )
        )
    )
    assert [result.passed for result in results] == [None, True]
    assert results[0].message.startswith(
        "[tool.pytest.ini_options] declines `xfail_strict`"
    )


@pytest.mark.parametrize(
    "reason",
    (
        pytest.param("", id="empty"),
        pytest.param("  ", id="blank"),
        pytest.param(True, id="boolean"),
        pytest.param(["Orchard closed."], id="list"),
        pytest.param({}, id="empty-table"),
    ),
)
def test_bootstrap_config_drift_wants_a_reason(reason):
    """An entry mapped to no reason declines nothing: the reason is the point."""
    local = tomlrt.loads(get_data_content("pytest.toml"))
    local["addopts"].remove("--numprocesses=logical")
    lint_repo_table = LintRepoConfig(
        declined={"pytest": {"addopts": {"--numprocesses=logical": reason}}}
    )
    results = tuple(
        check_bootstrap_config_drift(_tools({"pytest": local}, lint_repo_table))
    )
    assert [result.passed for result in results] == [False, False]
    assert '"--numprocesses=logical"' in results[0].message
    assert 'entry `pytest.addopts."--numprocesses=logical"` gives no reason' in (
        results[1].message
    )


@pytest.mark.parametrize(
    ("leaf", "verdict"),
    (
        pytest.param(
            ("pytest", "testpaths"),
            "`[tool.pytest]` carries what it names",
            id="carried-key",
        ),
        pytest.param(
            ("pytest", "addopts", "--durations=10"),
            "`[tool.pytest]` carries what it names",
            id="carried-member",
        ),
        pytest.param(
            ("pytest", "orchard"),
            "the bundled `pytest.toml` does not",
            id="key-the-template-lacks",
        ),
        pytest.param(
            ("pytest",),
            "`[tool.pytest]` carries what it names",
            id="whole-section",
        ),
        pytest.param(
            ("coverage", "run", "branch"),
            "the repository has no `[tool.coverage]` section",
            id="section-not-adopted",
        ),
        pytest.param(
            ("typos", "files"),
            "`typos` is not a tool config `init` seeds once",
            id="not-a-seeded-config",
        ),
    ),
)
def test_bootstrap_config_drift_reports_an_entry_that_declines_nothing(leaf, verdict):
    """A record that outlived its subject is reported, like the gap it hid.

    The section took the entry back, the template dropped it, or the path
    never named one: in each case the record now states a decision nobody is
    making, and the next real gap at that path would arrive already declined.
    """
    local = tomlrt.loads(get_data_content("pytest.toml"))
    results = tuple(
        check_bootstrap_config_drift(_tools({"pytest": local}, _declining(*leaf)))
    )
    assert [result.passed for result in results] == [True, False]
    assert "every entry" in results[0].message
    assert "declines nothing" in results[1].message
    assert verdict in results[1].message


def test_bootstrap_config_drift_points_a_list_entry_at_its_missing_member():
    """An entry naming a list the section carries points at the member it lacks.

    The entry was right while the section had no such key. Once the section
    gains the key without the member, the gap moves down to the member, and
    the record has to follow it there.
    """
    local = tomlrt.loads(get_data_content("pytest.toml"))
    local["addopts"].remove("--numprocesses=logical")
    results = tuple(
        check_bootstrap_config_drift(
            _tools({"pytest": local}, _declining("pytest", "addopts"))
        )
    )
    assert [result.passed for result in results] == [False, False]
    assert '"--numprocesses=logical"' in results[0].message
    assert "entry `pytest.addopts` declines nothing" in results[1].message
    assert '`pytest.addopts."--numprocesses=logical"`' in results[1].message


def test_bootstrap_config_drift_roster_entry_reads_the_declined_table():
    """The roster hands the check the table, not only the section it measures."""
    check = _roster_check("bootstrap-config-drift")
    local = tomlrt.loads(get_data_content("pytest.toml"))
    local["addopts"].remove("--numprocesses=logical")
    ctx = _tools(
        {"pytest": local}, _declining("pytest", "addopts", "--numprocesses=logical")
    )
    assert [result.passed for result in check.results(ctx)] == [None, True]


def test_bootstrap_config_drift_is_settled_in_this_repository():
    """This repository carries or declines every entry of its seeded templates.

    A declined table is keyed by its inline TOML, so the record stops applying
    the day that rendering changes. The check then only warns, which nobody
    reads on a green run.
    """
    pyproject = tomlrt.loads(
        (PROJECT_ROOT / "pyproject.toml").read_text(encoding="UTF-8")
    )
    ctx = LintContext(
        config=load_repomatic_config(pyproject), tool_table=pyproject["tool"]
    )
    results = check_bootstrap_config_drift(ctx)
    assert [result.message for result in results if result.passed is False] == []


def test_lint_context_keeps_the_configuration_it_is_given(tmp_path, monkeypatch):
    """`from_project` hands the checks the configuration the command resolved."""
    metadata_from_pyproject(tmp_path, monkeypatch, '[project]\nname = "basket"\n')
    config = Config(
        lint_repo=_declining("pytest", "testpaths"), minimum_release_age="3 days"
    )
    ctx = LintContext.from_project(config)
    assert ctx.config is config


@pytest.mark.parametrize("comp", BOOTSTRAP_CONFIGS, ids=lambda c: c.name)
def test_customizable_entries_exist_in_their_template(comp):
    """A placeholder declaration goes stale silently, and then hides real drift."""
    template = tomlrt.loads(get_data_content(comp.source_file))
    for path, member in comp.customizable_entries:
        assert _template_carries(template, path, member), (
            f"{comp.name}: `{path}` member {member!r} is no longer in"
            f" {comp.source_file}, so its exemption now hides a real gap."
        )


@pytest.mark.parametrize(
    "comp",
    tuple(
        comp
        for comp in COMPONENTS
        if isinstance(comp, ToolConfigComponent)
        and comp.sync_mode is not SyncMode.BOOTSTRAP
    ),
    ids=lambda c: c.name,
)
def test_customizable_entries_are_bootstrap_only(comp):
    """An ongoing sync re-derives the section, so it has no placeholder to keep."""
    assert not comp.customizable_entries


def _retired(tool_table: Mapping[str, Any], **texts: str) -> LintContext:
    """A context holding *tool_table* as `[tool]`, and *texts* as its workflows."""
    ctx = _tools(tool_table)
    ctx.__dict__["workflow_texts"] = {
        Path(f".github/workflows/{stem}.yaml"): text for stem, text in texts.items()
    }
    return ctx


@pytest.fixture
def retired_mypy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Record mypy as a dropped tool that reads its section itself.

    The tests of that branch then do not depend on what `RETIRED_TOOLS` lists.
    """
    monkeypatch.setattr(
        "repomatic.lint_repo.tool_config.RETIRED_TOOLS",
        (RetiredTool("mypy", release="8.6.0", successor="ty", reads_pyproject=True),),
    )


def test_retired_tool_sections_passes_without_one():
    """A repository carrying only live sections has nothing to drop."""
    results = tuple(check_retired_tool_sections(_retired({"ty": {}, "ruff": {}})))
    assert [result.passed for result in results] == [True]


@pytest.mark.parametrize("tool", RETIRED_TOOLS, ids=lambda tool: tool.name)
def test_retired_tool_sections_reports_the_section_of_a_dropped_tool(tool):
    """The warning names the release that dropped the tool, and its successor."""
    (result,) = check_retired_tool_sections(_retired({tool.name: {"fruit": "fig"}}))
    assert result.passed is False
    assert f"[tool.{tool.name}]" in result.message
    assert f"dropped in `{tool.release}`" in result.message
    assert f"`[tool.{tool.successor}]`" in result.message


@pytest.mark.usefixtures("retired_mypy")
@pytest.mark.parametrize(
    "step",
    (
        pytest.param("- run: uv run mypy src", id="run"),
        pytest.param("- run: uvx 'mypy==1.20.0' .", id="pinned-run"),
        pytest.param("- uses: jpetrucciani/mypy-check@v1", id="action"),
    ),
)
def test_retired_tool_sections_keeps_a_section_a_job_still_reads(step):
    """mypy reads `[tool.mypy]` itself, so a job that runs it keeps the section live."""
    workflow = f"jobs:\n  types:\n    runs-on: ubuntu-26.04\n    steps:\n      {step}\n"
    ctx = _retired({"mypy": {"strict": True}}, lint=workflow)
    (result,) = check_retired_tool_sections(ctx)
    assert result.passed is None
    assert "`lint.yaml:types`" in result.message


@pytest.mark.usefixtures("retired_mypy")
@pytest.mark.parametrize(
    "step",
    (
        pytest.param("- run: uv run ty check", id="other-tool"),
        pytest.param("- run: uv run mypyc --help", id="longer-word"),
        pytest.param("# - run: uv run mypy src", id="comment"),
    ),
)
def test_retired_tool_sections_reports_a_section_no_job_reads(step):
    """Another tool, a longer word and a commented-out step keep nothing live."""
    workflow = (
        "jobs:\n  types:\n    runs-on: ubuntu-26.04\n    steps:\n"
        f"      {step}\n      - run: echo plum\n"
    )
    (result,) = check_retired_tool_sections(_retired({"mypy": {}}, lint=workflow))
    assert result.passed is False


def test_retired_tool_sections_reports_a_bridged_section_a_job_runs():
    """actionlint never read `[tool.actionlint]`: only `repomatic run` did.

    A job that runs actionlint itself reads none of the section, so the
    section stays reported.
    """
    workflow = (
        "jobs:\n  actions:\n    runs-on: ubuntu-26.04\n    steps:\n"
        "      - uses: raven-actions/actionlint@v2\n"
    )
    ctx = _retired({"actionlint": {"fruit": "fig"}}, lint=workflow)
    (result,) = check_retired_tool_sections(ctx)
    assert result.passed is False


@pytest.mark.parametrize("tool", RETIRED_TOOLS, ids=lambda tool: tool.name)
def test_retired_tools_left_the_registry(tool):
    """A retired tool is gone from the registry, and its successor is in it.

    A tool still in the registry would be reported against its own section.
    """
    assert tool.name not in TOOL_REGISTRY
    assert tool.successor in TOOL_REGISTRY


@pytest.mark.parametrize(
    ("section", "passed"),
    (
        pytest.param(
            {"allowlist": {"paths": [r"\.env\.sample$"]}}, False, id="allowlist-only"
        ),
        pytest.param(
            {"extend": {"useDefault": False}, "allowlist": {"paths": ["fruit"]}},
            False,
            id="defaults-turned-off",
        ),
        pytest.param(
            {"extend": {"useDefault": True}, "allowlist": {"paths": ["fruit"]}},
            True,
            id="extends-the-defaults",
        ),
        pytest.param({"extend": {"path": "orchard.toml"}}, True, id="extends-a-file"),
        pytest.param(
            {"rules": [{"id": "apple-key", "regex": "apple-[0-9]{8}"}]},
            True,
            id="own-rules",
        ),
        pytest.param({}, None, id="empty-section-runs-with-defaults"),
    ),
)
def test_gitleaks_default_rules(section, passed, tmp_path, monkeypatch):
    """Only a section left with some rule set passes."""
    monkeypatch.chdir(tmp_path)
    result = check_gitleaks_default_rules(_tools({"gitleaks": section}))
    assert result.passed is passed


def test_gitleaks_default_rules_skips_a_section_a_native_config_outranks(
    tmp_path, monkeypatch
):
    """gitleaks reads a native `.gitleaks.toml` and never the section."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".gitleaks.toml").write_text("", encoding="UTF-8")
    ctx = _tools({"gitleaks": {"allowlist": {"paths": ["fruit"]}}})
    assert check_gitleaks_default_rules(ctx).passed is None


DEFAULT_GITIGNORE_RULES = parse_rules(GitignoreConfig().extra_content)
"""The rules of the default `gitignore.extra-content`, comments left out."""


def _gitignore(
    extra_content: str, lint_repo: LintRepoConfig | None = None
) -> LintContext:
    """A context whose `gitignore.extra-content` is *extra_content*.

    *lint_repo* is its `lint-repo` record, empty by default.
    """
    return LintContext(
        config=Config(
            gitignore=GitignoreConfig(extra_content=extra_content),
            lint_repo=lint_repo or LintRepoConfig(),
        )
    )


@pytest.mark.parametrize(
    ("extra_content", "passed"),
    (
        pytest.param(GitignoreConfig().extra_content, True, id="default"),
        pytest.param(
            GitignoreConfig().extra_content + "\n\n# Orchard notes.\nharvest/\n",
            True,
            id="default-extended",
        ),
        # A rewritten comment changes no rule.
        pytest.param(
            "\n".join(f"# Kept.\n{rule}" for rule in DEFAULT_GITIGNORE_RULES),
            True,
            id="comments-rewritten",
        ),
        pytest.param("# Orchard notes.\nharvest/\n", False, id="default-replaced"),
    ),
)
def test_gitignore_default_rules(extra_content, passed):
    """Only a value that keeps every rule of the default passes."""
    results = tuple(check_gitignore_default_rules(_gitignore(extra_content)))
    assert [result.passed for result in results] == [passed]


def test_gitignore_default_rules_names_each_rule_left_out():
    """The finding names the rules left out, and no rule the value keeps."""
    *kept, dropped = DEFAULT_GITIGNORE_RULES
    (result,) = check_gitignore_default_rules(_gitignore("\n".join(kept)))
    assert result.passed is False
    assert f"`{dropped}`" in result.message
    assert not [rule for rule in kept if f"`{rule}`" in result.message]


@pytest.mark.parametrize(
    "rule", [rule for rule in DEFAULT_GITIGNORE_RULES if any_depth_rule(rule) != rule]
)
def test_gitignore_default_rules_keeps_a_rule_in_its_any_depth_form(rule):
    """A `**/` form matches every path the default rule matches, so it keeps it."""
    value = "\n".join(
        any_depth_rule(other) if other == rule else other
        for other in DEFAULT_GITIGNORE_RULES
    )
    results = tuple(check_gitignore_default_rules(_gitignore(value)))
    assert [result.passed for result in results] == [True]


@pytest.mark.parametrize(
    "rule", [rule for rule in DEFAULT_GITIGNORE_RULES if any_depth_rule(rule) == rule]
)
def test_gitignore_default_rules_reports_a_narrower_rule(rule):
    """An anchored rule matches fewer paths than a default rule of any depth."""
    narrower = rule.replace("**/", "orchard/", 1)
    value = "\n".join(
        narrower if other == rule else other for other in DEFAULT_GITIGNORE_RULES
    )
    (result,) = check_gitignore_default_rules(_gitignore(value))
    assert result.passed is False
    assert f"`{rule}`" in result.message


def test_gitignore_default_rules_reports_a_decline_of_a_rule_kept_at_any_depth():
    """A rule kept in its `**/` form declines nothing, as a rule kept verbatim."""
    rule = next(
        rule for rule in DEFAULT_GITIGNORE_RULES if any_depth_rule(rule) != rule
    )
    value = "\n".join(any_depth_rule(other) for other in DEFAULT_GITIGNORE_RULES)
    results = tuple(
        check_gitignore_default_rules(
            _gitignore(value, _declining(*GITIGNORE_DECLINED_PATH, rule))
        )
    )
    assert [result.passed for result in results] == [True, False]
    assert "keeps the rule it names" in results[1].message


@pytest.mark.parametrize("rule", DEFAULT_GITIGNORE_RULES)
def test_gitignore_default_rules_declines_any_default_rule(rule):
    """Every rule the value can leave out can be declined, keyed by the rule."""
    kept = "\n".join(other for other in DEFAULT_GITIGNORE_RULES if other != rule)

    # The control: without the record, the absence is a warning that names the
    # key to write.
    (warning,) = check_gitignore_default_rules(_gitignore(kept))
    assert warning.passed is False
    assert f"`gitignore.extra-content.{json.dumps(rule)}`" in warning.message

    results = tuple(
        check_gitignore_default_rules(
            _gitignore(kept, _declining(*GITIGNORE_DECLINED_PATH, rule))
        )
    )
    assert [result.passed for result in results] == [None, True]
    assert results[0].message == (
        f"[tool.repomatic] gitignore.extra-content declines `{rule}`: Orchard closed."
    )
    assert "every other default rule" in results[1].message


def test_gitignore_default_rules_wants_a_reason():
    """A rule mapped to no reason stays reported, and so does the entry."""
    *kept, dropped = DEFAULT_GITIGNORE_RULES
    lint_repo_table = LintRepoConfig(
        declined={"gitignore": {"extra-content": {dropped: ""}}}
    )
    results = tuple(
        check_gitignore_default_rules(_gitignore("\n".join(kept), lint_repo_table))
    )
    assert [result.passed for result in results] == [False, False]
    assert f"`{dropped}`" in results[0].message
    assert "gives no reason" in results[1].message


@pytest.mark.parametrize(
    ("leaf", "verdict"),
    (
        pytest.param(
            (*GITIGNORE_DECLINED_PATH, DEFAULT_GITIGNORE_RULES[0]),
            "`gitignore.extra-content` keeps the rule it names",
            id="kept-rule",
        ),
        pytest.param(
            (*GITIGNORE_DECLINED_PATH, "harvest/"),
            "or the default does not carry it",
            id="rule-the-default-lacks",
        ),
        pytest.param(
            ("gitignore", "harvest/"),
            "names one default rule",
            id="rule-outside-the-value",
        ),
        pytest.param(GITIGNORE_DECLINED_PATH, "names one default rule", id="value"),
    ),
)
def test_gitignore_default_rules_reports_an_entry_that_declines_nothing(leaf, verdict):
    """A record that names no rule the value leaves out is reported in its turn."""
    results = tuple(
        check_gitignore_default_rules(
            _gitignore(GitignoreConfig().extra_content, _declining(*leaf))
        )
    )
    assert [result.passed for result in results] == [True, False]
    assert "every default rule" in results[0].message
    assert "declines nothing" in results[1].message
    assert verdict in results[1].message


def test_gitignore_default_rules_roster_entry_reads_the_declined_table():
    """The roster hands the check the declined table, not only the value."""
    check = _roster_check("gitignore-default-rules")
    *kept, dropped = DEFAULT_GITIGNORE_RULES
    ctx = _gitignore("\n".join(kept), _declining(*GITIGNORE_DECLINED_PATH, dropped))
    assert [result.passed for result in check.results(ctx)] == [None, True]


def test_bootstrap_config_drift_leaves_a_gitignore_rule_to_its_check():
    """A declined `.gitignore` rule names no tool config, so it is no finding here."""
    local = tomlrt.loads(get_data_content("pytest.toml"))
    results = tuple(
        check_bootstrap_config_drift(
            _tools(
                {"pytest": local},
                _declining(*GITIGNORE_DECLINED_PATH, "docs/_linkcheck/"),
            )
        )
    )
    assert [result.passed for result in results] == [True]


def test_gitignore_default_rules_applies_only_while_the_sync_runs():
    """With the sync off, the value reaches no file, so nothing is checked."""
    check = _roster_check("gitignore-default-rules")
    synced = LintContext(config=Config(gitignore=GitignoreConfig()))
    unsynced = LintContext(config=Config(gitignore=GitignoreConfig(sync=False)))
    assert check.applies(synced)
    assert not check.applies(unsynced)


ACTIONS_UPDATE = "  - package-ecosystem: github-actions\n    directory: /\n"
"""A Dependabot `updates` entry that `sync-action-pins` covers."""

CARGO_UPDATE = "  - package-ecosystem: cargo\n    directory: /\n"
"""A Dependabot `updates` entry no repomatic job covers."""

PIP_UPDATE = "  - package-ecosystem: pip\n    directory: /\n"
"""A Dependabot `updates` entry for the `pip` ecosystem, which no job covers."""

UV_UPDATE = "  - package-ecosystem: uv\n    directory: /\n"
"""A Dependabot `updates` entry that `sync-uv-lock` covers."""


def _dependabot_text(*entries: str) -> str:
    """A Dependabot config holding *entries* in its `updates` list."""
    return "version: 2\nupdates:\n" + "".join(entries)


def _dependabot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str | None,
    *,
    name: str = "dependabot.yml",
    config: Config | None = None,
) -> LintContext:
    """A context run from *tmp_path*, holding *text* as `.github/<name>`.

    No file is written when *text* is `None`.
    """
    monkeypatch.chdir(tmp_path)
    if text is not None:
        target = tmp_path / ".github" / name
        target.parent.mkdir(exist_ok=True)
        target.write_text(text, encoding="UTF-8")
    return LintContext(config=config or Config())


@pytest.mark.parametrize(
    ("text", "name", "passed"),
    (
        pytest.param(None, "dependabot.yml", True, id="missing-file"),
        pytest.param(
            _dependabot_text(ACTIONS_UPDATE, UV_UPDATE),
            "dependabot.yml",
            False,
            id="covered-entries-only",
        ),
        pytest.param(
            _dependabot_text(ACTIONS_UPDATE, CARGO_UPDATE, UV_UPDATE),
            "dependabot.yml",
            False,
            id="mixed",
        ),
        pytest.param(
            _dependabot_text(CARGO_UPDATE, PIP_UPDATE),
            "dependabot.yml",
            True,
            id="uncovered-only",
        ),
        pytest.param("updates: [\n", "dependabot.yml", None, id="unparseable"),
        pytest.param(
            _dependabot_text(ACTIONS_UPDATE),
            "dependabot.yaml",
            False,
            id="yaml-spelling",
        ),
    ),
)
def test_superseded_dependabot_updates(text, name, passed, tmp_path, monkeypatch):
    """Only a file asking for an update a repomatic job runs fails.

    An unparseable file is indeterminate: nothing tells which updates it asks
    for, so it neither passes nor fails.
    """
    ctx = _dependabot(tmp_path, monkeypatch, text, name=name)
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [passed]
    if text is not None:
        assert f"`.github/{name}`" in results[0].message


def test_superseded_dependabot_updates_names_the_covered_entries(tmp_path, monkeypatch):
    """The warning names each covered entry with its job, and keeps the file.

    The uncovered entry is named only as the reason the file stays, so the
    deletion of `init` is not offered.
    """
    text = _dependabot_text(ACTIONS_UPDATE, CARGO_UPDATE, UV_UPDATE)
    (result,) = check_superseded_dependabot_updates(
        _dependabot(tmp_path, monkeypatch, text)
    )
    assert result.passed is False
    assert (
        "so each bump arrives twice: `github-actions` on `/` (`sync-action-pins`),"
        " `uv` on `/` (`sync-uv-lock`)." in result.message
    )
    assert (
        "Remove them by hand, since the file also asks for updates no repomatic"
        " job runs: `cargo` on `/`." in result.message
    )
    assert "--delete-unmodified" not in result.message
    assert (
        "as `dependabot.updates.github-actions`, `dependabot.updates.uv`."
        in result.message
    )


def test_superseded_dependabot_updates_names_the_deletion_of_a_superseded_file(
    tmp_path, monkeypatch
):
    """A file of covered entries alone points at the `init` deletion."""
    text = _dependabot_text(ACTIONS_UPDATE, UV_UPDATE)
    (result,) = check_superseded_dependabot_updates(
        _dependabot(tmp_path, monkeypatch, text)
    )
    assert "`repomatic init --delete-unmodified`" in result.message
    assert "by hand" not in result.message


@pytest.mark.parametrize(
    "directory",
    ('"/"', '"."', '"/."', '"./"', '""'),
)
def test_superseded_dependabot_updates_reads_each_spelling_of_the_root(
    directory, tmp_path, monkeypatch
):
    """Every spelling of the repository root counts as the root."""
    text = _dependabot_text(f"  - package-ecosystem: uv\n    directory: {directory}\n")
    results = tuple(
        check_superseded_dependabot_updates(_dependabot(tmp_path, monkeypatch, text))
    )
    assert [result.passed for result in results] == [False]


@pytest.mark.parametrize(
    ("entry", "repomatic"),
    (
        pytest.param(PIP_UPDATE, {}, id="pip"),
        pytest.param(
            "  - package-ecosystem: uv\n    directory: /docs\n", {}, id="subdirectory"
        ),
        pytest.param(
            '  - package-ecosystem: uv\n    directories: ["/", "/docs"]\n',
            {},
            id="root-and-subdirectory",
        ),
        pytest.param(
            "  - package-ecosystem: github-actions\n"
            "    directory: /.github/actions/fig\n",
            {},
            id="composite-action",
        ),
        pytest.param("  - package-ecosystem: uv\n", {}, id="no-directory"),
        pytest.param(UV_UPDATE, {"uv-lock": {"sync": False}}, id="uv-lock-off"),
        pytest.param(
            ACTIONS_UPDATE, {"action-pins": {"sync": False}}, id="action-pins-off"
        ),
    ),
)
def test_superseded_dependabot_updates_leaves_an_uncovered_entry_alone(
    entry, repomatic, tmp_path, monkeypatch
):
    """An entry counts only on the root, and only while its job runs.

    `sync-uv-lock` re-locks the root `uv.lock` alone, and a job turned off in
    `[tool.repomatic]` leaves its ecosystem to Dependabot.
    """
    config = load_repomatic_config({"tool": {"repomatic": repomatic}})
    ctx = _dependabot(tmp_path, monkeypatch, _dependabot_text(entry), config=config)
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [True]


@pytest.mark.parametrize("name", ROOT_ACTION_FILES)
def test_superseded_dependabot_updates_leaves_a_published_action_to_dependabot(
    name, tmp_path, monkeypatch
):
    """Dependabot reads the root action metadata, which `sync-action-pins` skips."""
    ctx = _dependabot(tmp_path, monkeypatch, _dependabot_text(ACTIONS_UPDATE))
    (tmp_path / name).write_text("name: Fig\n", encoding="UTF-8")
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [True]


def test_superseded_dependabot_updates_passes_a_file_asking_for_nothing(
    tmp_path, monkeypatch
):
    """A file with no `updates` asks for no update, so it duplicates none."""
    ctx = _dependabot(tmp_path, monkeypatch, "version: 2\n")
    (result,) = check_superseded_dependabot_updates(ctx)
    assert result.passed is True
    assert not ctx.dependabot_configs[0].superseded


@pytest.mark.parametrize(
    ("text", "error"),
    (
        pytest.param("updates: [\n", "not valid YAML at line", id="invalid-yaml"),
        pytest.param("- fig\n", "not a YAML mapping", id="list-document"),
        pytest.param("", "not a YAML mapping", id="empty-file"),
        pytest.param("updates: fig\n", "`updates` is not a list", id="updates-text"),
        pytest.param(
            "updates: [fig]\n", "an `updates` entry is not a mapping", id="entry-text"
        ),
        pytest.param(
            "updates:\n  - directory: /\n",
            "names no `package-ecosystem`",
            id="no-ecosystem",
        ),
        pytest.param(
            "updates:\n  - package-ecosystem: uv\n    directory: [/]\n",
            "the `uv` entry names a directory that is not text",
            id="directory-list",
        ),
        pytest.param(
            "updates:\n  - package-ecosystem: uv\n    directories: /\n",
            "the `uv` entry names a directory that is not text",
            id="directories-text",
        ),
    ),
)
def test_dependabot_config_keeps_the_reason_it_cannot_read_a_file(text, error):
    """A file it cannot read is neither clean nor superseded."""
    config = DependabotConfig.parse(
        ".github/dependabot.yml", text, DependabotConfig.COVERED_ECOSYSTEMS
    )
    assert config.error is not None
    assert error in config.error
    assert config.updates == ()
    assert config.verdict() is None
    assert not config.superseded


@pytest.mark.parametrize(
    ("ecosystem", "job"), tuple(DependabotConfig.COVERED_ECOSYSTEMS.items())
)
def test_covered_ecosystems_name_a_dependency_updater(ecosystem, job, tmp_path):
    """Each covered ecosystem names a dependency updater, which its switch stops.

    `DependabotConfig.updaters` reads the switch of `sync-X` as `X.sync`, so
    the updater's own key must follow that shape.
    """
    operation = OPERATIONS_BY_NAME[job]
    assert operation.config_key == f"{job.removeprefix('sync-')}.sync"
    assert DependabotConfig.updaters(Config(), tmp_path)[ecosystem] == job
    table, _, key = operation.config_key.partition(".")
    config = load_repomatic_config({"tool": {"repomatic": {table: {key: False}}}})
    assert ecosystem not in DependabotConfig.updaters(config, tmp_path)


def test_superseded_dependabot_updates_declines_an_ecosystem(tmp_path, monkeypatch):
    """A kept ecosystem is reported with its reason, in place of the warning."""
    config = Config(lint_repo=_declining(*DEPENDABOT_DECLINED_PATH, "github-actions"))
    ctx = _dependabot(
        tmp_path, monkeypatch, _dependabot_text(ACTIONS_UPDATE), config=config
    )
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [None, True]
    assert results[0].message == (
        "`.github/dependabot.yml` keeps `github-actions` with Dependabot:"
        " Orchard closed."
    )
    assert "no other update" in results[1].message


def test_superseded_dependabot_updates_reports_what_a_decline_leaves(
    tmp_path, monkeypatch
):
    """The other covered entries stay reported, and the record keeps the file."""
    config = Config(lint_repo=_declining(*DEPENDABOT_DECLINED_PATH, "github-actions"))
    text = _dependabot_text(ACTIONS_UPDATE, UV_UPDATE)
    ctx = _dependabot(tmp_path, monkeypatch, text, config=config)
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [None, False]
    assert "`uv` on `/` (`sync-uv-lock`)" in results[1].message
    assert "`github-actions` on" not in results[1].message
    assert "keeps the file from the deletion" in results[1].message


def test_superseded_dependabot_updates_wants_a_reason(tmp_path, monkeypatch):
    """An ecosystem mapped to no reason stays reported, and so does the entry."""
    lint_repo_table = LintRepoConfig(
        declined={"dependabot": {"updates": {"github-actions": ""}}}
    )
    ctx = _dependabot(
        tmp_path,
        monkeypatch,
        _dependabot_text(ACTIONS_UPDATE),
        config=Config(lint_repo=lint_repo_table),
    )
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [False, False]
    assert "`github-actions` on `/`" in results[0].message
    assert "gives no reason" in results[1].message


@pytest.mark.parametrize(
    ("leaf", "verdict"),
    (
        pytest.param(
            (*DEPENDABOT_DECLINED_PATH, "cargo"),
            "no Dependabot config asks for `cargo` updates that a repomatic job runs",
            id="uncovered-ecosystem",
        ),
        pytest.param(
            (*DEPENDABOT_DECLINED_PATH, "uv"),
            "no Dependabot config asks for `uv` updates that a repomatic job runs",
            id="ecosystem-the-file-lacks",
        ),
        pytest.param(
            ("dependabot", "github-actions"),
            "names one ecosystem, as the key after `dependabot.updates`",
            id="ecosystem-outside-the-list",
        ),
        pytest.param(
            DEPENDABOT_DECLINED_PATH,
            "names one ecosystem, as the key after `dependabot.updates`",
            id="list",
        ),
    ),
)
def test_superseded_dependabot_updates_reports_an_entry_that_declines_nothing(
    leaf, verdict, tmp_path, monkeypatch
):
    """A record that keeps no reported ecosystem is reported in its turn."""
    ctx = _dependabot(
        tmp_path,
        monkeypatch,
        _dependabot_text(CARGO_UPDATE, PIP_UPDATE),
        config=Config(lint_repo=_declining(*leaf)),
    )
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [True, False]
    assert "declines nothing" in results[1].message
    assert verdict in results[1].message


def test_superseded_dependabot_updates_judges_no_record_beside_an_unreadable_file(
    tmp_path, monkeypatch
):
    """A file that does not parse may hold the ecosystem a record keeps."""
    ctx = _dependabot(
        tmp_path,
        monkeypatch,
        "updates: [\n",
        config=Config(lint_repo=_declining(*DEPENDABOT_DECLINED_PATH, "uv")),
    )
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [None]


def test_superseded_dependabot_updates_reads_both_spellings(tmp_path, monkeypatch):
    """GitHub accepts both extensions, so a repository holding both gets two lines."""
    ctx = _dependabot(tmp_path, monkeypatch, _dependabot_text(ACTIONS_UPDATE))
    (tmp_path / ".github" / "dependabot.yaml").write_text(
        _dependabot_text(CARGO_UPDATE), encoding="UTF-8"
    )
    results = tuple(check_superseded_dependabot_updates(ctx))
    assert [result.passed for result in results] == [False, True]
    assert "`.github/dependabot.yml`" in results[0].message
    assert "`.github/dependabot.yaml`" in results[1].message


def test_superseded_dependabot_updates_roster_entry_needs_no_repository(
    tmp_path, monkeypatch
):
    """The roster runs the check on the checkout alone, no repository named."""
    check = _roster_check("superseded-dependabot-updates")
    ctx = _dependabot(tmp_path, monkeypatch, _dependabot_text(UV_UPDATE))
    assert ctx.repo is None
    assert check.applies(ctx)
    assert [result.passed for result in check.results(ctx)] == [False]


def test_bootstrap_config_drift_leaves_a_dependabot_ecosystem_to_its_check():
    """A kept Dependabot ecosystem names no tool config, so it is no finding here."""
    local = tomlrt.loads(get_data_content("pytest.toml"))
    results = tuple(
        check_bootstrap_config_drift(
            _tools({"pytest": local}, _declining(*DEPENDABOT_DECLINED_PATH, "uv"))
        )
    )
    assert [result.passed for result in results] == [True]


def _lint_context_in(tmp_path, monkeypatch, **fields) -> LintContext:
    """A `LintContext` whose filesystem lookups resolve inside *tmp_path*."""
    monkeypatch.chdir(tmp_path)
    return LintContext(**fields)


def test_cloudflare_redirects_clean_file_passes(tmp_path, monkeypatch):
    """A file the engine keeps whole reports one green line."""
    (tmp_path / "_redirects").write_text(
        "/old /new 301\n/blog/* /articles/:splat 301\n",
        encoding="UTF-8",
    )
    ctx = _lint_context_in(tmp_path, monkeypatch)
    results = list(check_cloudflare_redirects(ctx))
    assert [result.passed for result in results] == [True]
    assert "2 rules survive" in results[0].message


def test_cloudflare_redirects_reports_dropped_rules(tmp_path, monkeypatch):
    """Every line the engine drops surfaces with its file position.

    These are the failures `wrangler deploy` swallows: a duplicate
    source, a bad status, an infinite loop. Each dropped line is a redirect
    that looks committed and is dead in production.
    """
    (tmp_path / "_redirects").write_text(
        "/a /b 301\n"
        "/a /c 301\n"  # Duplicate source, first one wins silently.
        "/d /e 418\n"  # Status the engine refuses.
        "/f/ /f/index.html\n",  # Infinite loop through .html stripping.
        encoding="UTF-8",
    )
    ctx = _lint_context_in(tmp_path, monkeypatch)
    messages = [
        result.message
        for result in check_cloudflare_redirects(ctx)
        if result.passed is False
    ]
    assert len(messages) == 3
    assert "duplicate rule" in messages[0]
    assert "Valid status codes" in messages[1]
    assert "Infinite loop" in messages[2]


def test_cloudflare_redirects_reports_budget_abort_and_misordering(
    tmp_path, monkeypatch
):
    """The silent kill switch: statics after a dynamic burn the 100 budget.

    The file below opens with a dynamic rule, so every following static is
    charged against the dynamic budget of 100. The 101st charged rule (line
    101, however static it looks) aborts the parse, and everything below it
    is discarded without a word from the deploy pipeline.
    """
    lines = ["/blog/* /articles/:splat 301"]
    lines += [f"/old-{index} /new-{index} 301" for index in range(100)]
    lines += ["/casualty /survivor 301"]
    (tmp_path / "_redirects").write_text("\n".join(lines) + "\n", encoding="UTF-8")
    ctx = _lint_context_in(tmp_path, monkeypatch)
    failures = [
        result.message
        for result in check_cloudflare_redirects(ctx)
        if result.passed is False
    ]
    assert any("stops reading at line 101" in message for message in failures)
    # The messages read the budgets off the engine replica's constants.
    assert any("2000-rule static budget" in message for message in failures)
    # Lines 2 to 100 survive as dynamically-charged statics; line 101 died on
    # the budget and line 102 was never read.
    assert any("99 exact rule(s) sit below" in message for message in failures)
    # The count alone does not say which URL broke, so the abort names them.
    assert any("/casualty no longer redirects" in message for message in failures)


def test_cloudflare_redirects_names_a_url_a_surviving_pattern_captured(
    tmp_path, monkeypatch
):
    """An abandoned exact rule whose URL a broader pattern now answers.

    The reader can find a dead redirect by following it. One that still
    redirects, to somewhere its author never wrote, looks healthy from the
    outside, so naming the new destination is the only way it surfaces.
    """
    lines = [f"/p{index}/:x /new{index} 301" for index in range(99)]
    lines += ["/fruit/* /harvest 301"]  # 100th dynamic rule, still parsed.
    lines += ["/burst/:y /boom 301"]  # 101st: the budget dies here.
    lines += ["/fruit/papaya /papaya-harvest 301"]  # Abandoned below the line.
    (tmp_path / "_redirects").write_text("\n".join(lines) + "\n", encoding="UTF-8")
    ctx = _lint_context_in(tmp_path, monkeypatch)
    failures = [
        result.message
        for result in check_cloudflare_redirects(ctx)
        if result.passed is False
    ]
    assert any(
        "/fruit/papaya now redirects to /harvest instead of /papaya-harvest" in message
        for message in failures
    )


def test_cloudflare_redirects_caps_the_urls_it_names(tmp_path, monkeypatch):
    """A tail of hundreds is summarized, not dumped into one lint message."""
    lines = [f"/p{index}/:x /new{index} 301" for index in range(101)]
    lines += [f"/lost-{index} /found-{index} 301" for index in range(20)]
    (tmp_path / "_redirects").write_text("\n".join(lines) + "\n", encoding="UTF-8")
    ctx = _lint_context_in(tmp_path, monkeypatch)
    abort = next(
        result.message
        for result in check_cloudflare_redirects(ctx)
        if result.passed is False and "stops reading" in result.message
    )
    assert abort.count("no longer redirects") == MAX_REPORTED_DEAD_URLS
    # 101st dynamic rule plus 20 abandoned exact rules, minus the 5 named.
    assert "and 16 more rule(s) below them" in abort


def test_cloudflare_redirects_names_the_exact_rules_a_pattern_shadows(
    tmp_path, monkeypatch
):
    """An exact rule below a pattern that matches it is dead, and the lint says so.

    Moving it above the patterns is the fix, and it is also a change: the rule
    starts to fire. The failure names each such rule with the pattern that
    answers in its place, so the reader knows which answers the reorder moves.
    """
    (tmp_path / "_redirects").write_text(
        "/fruits/* /basket/:splat 301\n/fruits/pear /pear 301\n/roots/beet /beet 301\n",
        encoding="UTF-8",
    )
    ctx = _lint_context_in(tmp_path, monkeypatch)
    failures = [
        result.message
        for result in check_cloudflare_redirects(ctx)
        if result.passed is False
    ]
    assert len(failures) == 1
    assert "2 exact rule(s) sit below" in failures[0]
    assert "/fruits/pear (line 2) is answered by /fruits/* on line 1" in failures[0]
    # The other late rule still fires: no pattern matches its source.
    assert "/roots/beet" not in failures[0]


def test_cloudflare_redirects_names_the_patterns_that_never_fire(tmp_path, monkeypatch):
    """A narrow pattern above a broad one is dead on a live Worker.

    `wrangler dev` runs the same file in the order of its lines, where the
    narrow rules answer. So the lint is what tells the author before the deploy.
    """
    (tmp_path / "_redirects").write_text(
        "/fruits/fig/* /fig/:splat 301\n"
        "/fruits/pear/* /pear/:splat 301\n"
        "/fruits/* /basket/:splat 301\n",
        encoding="UTF-8",
    )
    ctx = _lint_context_in(tmp_path, monkeypatch)
    failures = [
        result.message
        for result in check_cloudflare_redirects(ctx)
        if result.passed is False
    ]
    assert len(failures) == 1
    assert failures[0].startswith(
        "_redirects:3: /fruits/* takes"
        " /fruits/fig/sample from /fruits/fig/* (line 1);"
        " /fruits/pear/sample from /fruits/pear/* (line 2)."
    )


def test_cloudflare_redirects_caps_the_patterns_it_names(tmp_path, monkeypatch):
    """One broad source can take the paths of every other pattern of the file."""
    lines = [f"/crate-{index}/* /shelf-{index} 301" for index in range(20)]
    lines += ["/* /basket 301"]
    (tmp_path / "_redirects").write_text("\n".join(lines) + "\n", encoding="UTF-8")
    ctx = _lint_context_in(tmp_path, monkeypatch)
    (failure,) = (
        result.message
        for result in check_cloudflare_redirects(ctx)
        if result.passed is False
    )
    assert failure.count(" from /crate-") == MAX_REPORTED_DEAD_URLS
    assert f"and the paths of {20 - MAX_REPORTED_DEAD_URLS} more rule(s)" in failure


@pytest.mark.parametrize(
    ("line", "fragment"),
    (
        pytest.param(
            "/fruits/*/crate/* /basket 301",
            "cannot compile the source /fruits/*/crate/*",
            id="two-splats",
        ),
        pytest.param(
            "/tree/:kind /orchard/:variety 301",
            "holds :variety",
            id="name-never-captured",
        ),
        pytest.param("/tree/* /orchard/* 301", "holds *", id="literal-star"),
    ),
)
def test_cloudflare_redirects_reports_rules_that_cannot_work(
    tmp_path, monkeypatch, line, fragment
):
    """Rules the parser keeps and production still breaks, each with its line.

    The engine reports none of them: it drops a source it cannot compile at
    run time, and a destination token it does not replace reaches the visitor
    as literal text.
    """
    (tmp_path / "_redirects").write_text(
        f"/herbs /garden 301\n{line}\n", encoding="UTF-8"
    )
    ctx = _lint_context_in(tmp_path, monkeypatch)
    failures = [
        result.message
        for result in check_cloudflare_redirects(ctx)
        if result.passed is False
    ]
    assert len(failures) == 1
    assert failures[0].startswith("_redirects:2:")
    assert fragment in failures[0]


def test_cloudflare_redirects_accepts_a_literal_colon_in_an_exact_rule(
    tmp_path, monkeypatch
):
    """An exact source captures nothing, so a colon in its destination is text."""
    (tmp_path / "_redirects").write_text(
        "/guide https://example.org/wiki/Help:Contents 301\n", encoding="UTF-8"
    )
    ctx = _lint_context_in(tmp_path, monkeypatch)
    results = list(check_cloudflare_redirects(ctx))
    assert [result.passed for result in results] == [True]


def test_cloudflare_redirects_check_is_fatal_and_gated_on_the_file():
    """The roster entry must fail the run: dropped rules are already broken."""
    check = _roster_check("cloudflare-redirects")
    assert check.fatal
    context_with = LintContext()
    context_with.__dict__["redirects_files"] = [Path("_redirects")]
    context_without = LintContext()
    context_without.__dict__["redirects_files"] = []
    assert check.applies(context_with)
    assert not check.applies(context_without)


def test_cloudflare_redirects_honours_gitignore(tmp_path, monkeypatch):
    """A generated copy of the file must not be audited, only the source.

    A static site build copies `_redirects` verbatim into its output tree, so
    without the gitignore filter every finding would be reported twice, and a
    stale build artifact could fail the lint after the source was fixed.
    """
    (tmp_path / "_redirects").write_text("/a /b 301\n", encoding="UTF-8")
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "_redirects").write_text("/a /b 301\n", encoding="UTF-8")
    (tmp_path / ".gitignore").write_text("output/\n", encoding="UTF-8")
    ctx = _lint_context_in(tmp_path, monkeypatch)
    assert ctx.redirects_files == [Path("_redirects")]


def test_minimal_run():
    """A context naming nothing fails no check."""
    assert not _fails(LintContext())


def test_cli_passes_a_project_with_nothing_wrong(tmp_path, monkeypatch):
    """`lint-repo` prints each verdict and exits 0 when no fatal check fails."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("REPOMATIC_PAT", raising=False)
    result = CliRunner().invoke(repomatic, ["lint-repo"])
    assert result.exit_code == 0, result.output
    assert "ℹ PAT capability checks: skipped (no REPOMATIC_PAT)" in result.output
    assert "::error::" not in result.output


def test_cli_fails_on_a_fatal_finding(tmp_path, monkeypatch):
    """A fatal check failing turns into an error annotation and exit code 1."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("REPOMATIC_PAT", raising=False)
    (tmp_path / "_redirects").write_text("/a /b 301\n/a /c 301\n", encoding="UTF-8")
    result = CliRunner().invoke(repomatic, ["lint-repo"])
    assert result.exit_code == 1, result.output
    assert "::error::" in result.output
    assert "✗ _redirects:2:" in result.output


def _topics_context(topics: list[str], keywords: list[str]) -> LintContext:
    """A context whose repository carries *topics*, and the project *keywords*."""
    return _offline(
        repo="owner/repo", keywords=keywords, repo_object={"topics": topics}
    )


def test_topics_all_in_keywords():
    """No warning when all topics are in keywords."""
    result = check_topics_subset_of_keywords(
        _topics_context(["python", "automation"], ["python", "automation", "cli"])
    )
    assert result.passed is True
    assert "2" in result.message


def test_topics_extra_not_in_keywords():
    """Warning when topics exist that are not in keywords."""
    result = check_topics_subset_of_keywords(
        _topics_context(["python", "unknown-topic"], ["python", "cli"])
    )
    assert result.passed is False
    assert "unknown-topic" in result.message


def test_topics_match_keywords_case_insensitively():
    """GitHub lowercases topics, so a capitalized keyword still counts."""
    result = check_topics_subset_of_keywords(
        _topics_context(["cli", "mmdf", "babyl"], ["CLI", "MMDF", "Babyl"])
    )
    assert result.passed is True


@pytest.mark.parametrize(
    "keyword", ("Weather forecast", "weather  forecast", " Weather forecast ")
)
def test_topics_match_multi_word_keywords(keyword):
    """A topic holds no whitespace, so a phrase counts as its hyphenated form."""
    result = check_topics_subset_of_keywords(
        _topics_context(["weather-forecast"], [keyword])
    )
    assert result.passed is True


def test_topics_phrase_keyword_does_not_declare_its_words():
    """A phrase declares its hyphenated topic, not one topic per word."""
    result = check_topics_subset_of_keywords(
        _topics_context(["weather-forecast", "weather"], ["Weather forecast"])
    )
    assert result.passed is False
    assert "keywords: weather. " in result.message


def test_topics_unreadable_repository():
    """Skip gracefully when the repository object cannot be read."""
    result = check_topics_subset_of_keywords(
        _offline(repo="owner/repo", keywords=["python"])
    )
    assert result.passed is None
    assert "skipped" in result.message


def test_topics_empty_response():
    """Skip when no topics are set on the repo."""
    result = check_topics_subset_of_keywords(_topics_context([], ["python"]))
    assert result.passed is None
    assert "skipped" in result.message


FRAGMENT_GUARD_CONF = (
    'extensions = ["myst_parser", "click_extra.sphinx"]\n'
    'click_extra_fail_on_warnings = ["myst.xref_missing"]\n'
)
"""A `conf.py` whose build fails on a fragment link that lands nowhere."""

SET_FAIL_ON_WARNINGS = 'set `click_extra_fail_on_warnings = ["myst.xref_missing"]`'
"""The fix a `conf.py` gets when no fail-on-warnings entry covers the type."""

ADD_CLICK_EXTRA_SPHINX = "add `click_extra.sphinx` to `extensions`"
"""The fix a `conf.py` gets when no loaded extension reads the setting."""


@pytest.mark.parametrize(
    ("conf", "fixes"),
    (
        pytest.param(FRAGMENT_GUARD_CONF, (), id="guarded"),
        pytest.param(
            'extensions = ["myst_parser", "click_extra.sphinx"]\n'
            'click_extra_fail_on_warnings = ["myst"]\n',
            (),
            id="whole-myst-type",
        ),
        pytest.param(
            'extensions = ["myst_parser", "click_extra.sphinx.fail_on_warnings"]\n'
            'click_extra_fail_on_warnings = ["myst.xref_missing"]\n',
            (),
            id="submodule-extension",
        ),
        pytest.param(
            'extensions = ["myst_parser", "click_extra.sphinx"]\n',
            (SET_FAIL_ON_WARNINGS,),
            id="unset",
        ),
        pytest.param(
            'extensions = ["myst_parser", "click_extra.sphinx"]\n'
            'click_extra_fail_on_warnings = ["ref.python"]\n',
            (SET_FAIL_ON_WARNINGS,),
            id="other-types-only",
        ),
        pytest.param(
            'extensions = ["myst_parser"]\n'
            'click_extra_fail_on_warnings = ["myst.xref_missing"]\n',
            (ADD_CLICK_EXTRA_SPHINX,),
            id="no-extension-reads-it",
        ),
        pytest.param(
            'extensions = ["myst_parser"]\n',
            (SET_FAIL_ON_WARNINGS, ADD_CLICK_EXTRA_SPHINX),
            id="neither",
        ),
        pytest.param(
            FRAGMENT_GUARD_CONF + 'suppress_warnings = ["myst.header", "myst"]\n',
            ("remove `myst` from `suppress_warnings`",),
            id="suppressed-type",
        ),
        pytest.param(
            FRAGMENT_GUARD_CONF + 'suppress_warnings = ["myst.xref_missing"]\n',
            ("remove `myst.xref_missing` from `suppress_warnings`",),
            id="suppressed-subtype",
        ),
    ),
)
def test_sphinx_fragment_links(tmp_path, monkeypatch, conf, fixes):
    """The build fails on `myst.xref_missing` only when three settings agree.

    The setting must list the type, an extension must read it, and no
    `suppress_warnings` entry may hide the type from it. A failure names every
    fix it needs, so one read of the warning is enough to repair `conf.py`.
    """
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "conf.py").write_text(conf, encoding="UTF-8")
    result = check_sphinx_fragment_links(_lint_context_in(tmp_path, monkeypatch))
    if fixes:
        assert result.passed is False
        assert result.message.endswith(f"To fail the build, {' and '.join(fixes)}.")
    else:
        assert result.passed is True
        assert result.message.endswith("fails the build on a dead fragment link.")


def test_sphinx_fragment_links_only_applies_to_a_myst_project():
    """A project without MyST-Parser has no `myst.xref_missing` to fail on."""
    check = _roster_check("sphinx-fragment-links")
    assert check.applies(LintContext()) is False
    assert check.applies(LintContext(is_sphinx=True)) is False
    assert check.applies(LintContext(is_sphinx=True, uses_myst=True)) is True


@pytest.mark.parametrize(
    ("pages", "message"),
    (
        pytest.param(
            {"install.md": "# {octicon}`download` Installation\n"},
            None,
            id="registry-octicon",
        ),
        pytest.param(
            {"install.md": "(install)=\n\n# Installation\n"},
            "docs/install.md has no octicon in its title: the octicon"
            " registry gives it `download`.",
            id="no-octicon",
        ),
        pytest.param(
            {"install.md": "# {octicon}`rocket` Installation\n"},
            "docs/install.md takes `rocket`, where the octicon registry gives"
            " `download`.",
            id="other-octicon",
        ),
        pytest.param(
            {"papaya.md": "# {octicon}`zap` Papaya\n"},
            "docs/papaya.md takes `zap`, but no row of the octicon registry"
            " lists the page. Add it to `repomatic/data/octicons.toml` in"
            " repomatic.",
            id="unregistered-page",
        ),
        pytest.param(
            {"install.md": "# {octicon}`package` Installation\n"},
            "docs/install.md takes `package`, an octicon that the sidebar"
            " draws beside a generated entry: the octicon registry gives it"
            " `download`.",
            id="sidebar-octicon",
        ),
        pytest.param(
            {
                "architectures.md": "# {octicon}`cpu` Architectures\n",
                "concurrency.md": "# {octicon}`cpu` Concurrency\n",
            },
            "docs/architectures.md, docs/concurrency.md take the same octicon,"
            " `cpu`, which only pages the registry declares a family may"
            " share.",
            id="shared-octicon",
        ),
        pytest.param(
            {
                "bar-plugin.md": "# {octicon}`plug` Bar plugin\n",
                "gnome-shell.md": "# {octicon}`plug` GNOME Shell extension\n",
            },
            None,
            id="family",
        ),
        pytest.param(
            {
                "papaya.md": "# `papaya` package\n",
                "papaya.fruit.md": "# `papaya.fruit` module\n",
            },
            None,
            id="generated-pages",
        ),
        pytest.param(
            {"index.md": "```{include} ../readme.md\n```\n"},
            None,
            id="no-title",
        ),
        # A shell comment in a code block is no title.
        pytest.param(
            {
                "index.md": "```{include} ../readme.md\n```\n\n"
                "```shell-session\n# Install the orchard.\n$ uv tool install papaya\n"
                "```\n\n~~~shell-session\n# Pick a pear.\n~~~\n"
            },
            None,
            id="fenced-comment",
        ),
        pytest.param(
            {"tutorials/ci.md": "# {octicon}`rocket` Set up a CI machine\n"},
            "docs/tutorials/ci.md takes `rocket`, where the octicon registry gives"
            " `container`.",
            id="nested-page",
        ),
    ),
)
def test_title_octicons(tmp_path, monkeypatch, pages, message):
    """Each page title takes the octicon of its registry row, and only its row.

    A page that the registry does not list, a sidebar octicon, and two pages
    sharing an octicon outside a declared family each warn. A generated module
    page and a page with no `#` title are not checked, and neither is a `#` line
    inside a code fence. A page in a subfolder matches its row by its file name.
    """
    docs = tmp_path / "docs"
    docs.mkdir()
    for name, content in pages.items():
        page = docs / name
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(content, encoding="UTF-8")
    results = list(check_title_octicons(_lint_context_in(tmp_path, monkeypatch)))
    if message:
        assert results == [CheckResult(False, message)]
    else:
        assert results == [
            CheckResult(True, "Each docs page title takes its registry octicon.")
        ]


def test_title_octicons_only_applies_to_a_myst_project():
    """The check reads the MyST pages of a Sphinx project."""
    check = _roster_check("title-octicons")
    assert check.applies(LintContext()) is False
    assert check.applies(LintContext(is_sphinx=True)) is False
    assert check.applies(LintContext(is_sphinx=True, uses_myst=True)) is True


def test_octicon_registry_is_consistent():
    """The rows sort by octicon, and each pattern resolves to its own row.

    A page that two rows list resolves to the first, so the second row fails. No
    row takes a sidebar octicon, and a family names pages of its own row.
    """
    registry = OcticonRegistry.load()
    assert list(registry.icons) == sorted(registry.icons)
    for icon, patterns in registry.icons.items():
        for pattern in patterns:
            assert registry.icon_of(pattern) == icon, pattern
    assert not SIDEBAR_OCTICONS & set(registry.icons)
    for icon, patterns in registry.families.items():
        assert set(patterns) <= set(registry.icons[icon]), icon


def test_sphinx_docs_agent_carries_the_octicon_registry():
    """The registry table of the `sphinx-docs` agent renders from the data file.

    The agent ships to repositories that have no copy of the data file, so it
    carries the table itself. `docs/docs_update.py`, which `repomatic
    update-docs` runs, rewrites the table after an edit to the data file.
    """
    agent = (PROJECT_ROOT / ".claude" / "agents" / "sphinx-docs.md").read_text(
        encoding="UTF-8"
    )
    assert f"\n\n{OcticonRegistry.load().markdown_table()}\n\n" in agent


def _sponsors(*, has_sponsors: bool = True) -> dict:
    """A GraphQL `data` envelope for the funding check, already unwrapped."""
    return {"repositoryOwner": {"hasSponsorsListing": has_sponsors}}


@pytest.mark.parametrize("filename", ("FUNDING.yml", "funding.yml"))
def test_funding_file_exists(tmp_path, monkeypatch, filename):
    """No warning when funding file already exists, whatever its case."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / filename).write_text("github: owner\n", encoding="UTF-8")
    result = check_funding_file(_offline(repo="owner/repo"))
    assert result.passed is True
    assert "found" in result.message


def test_funding_missing_with_sponsors(tmp_path, monkeypatch):
    """Warning when owner has sponsors but no funding file."""
    monkeypatch.chdir(tmp_path)
    with patch("repomatic.lint_repo.repo.gh_graphql") as mock_gh:
        mock_gh.return_value = _sponsors(has_sponsors=True)
        result = check_funding_file(
            _offline(repo="owner/repo", repo_object={"fork": False})
        )
    assert result.passed is False
    assert "FUNDING.yml" in result.message
    assert "Sponsor" in result.message
    mock_gh.assert_called_once()
    assert mock_gh.call_args.kwargs == {"owner": "owner"}


def test_funding_skipped_for_fork(tmp_path, monkeypatch):
    """Skip funding check for forked repositories, before asking about Sponsors."""
    monkeypatch.chdir(tmp_path)
    with patch("repomatic.lint_repo.repo.gh_graphql") as mock_gh:
        result = check_funding_file(
            _offline(repo="owner/repo", repo_object={"fork": True})
        )
    assert result.passed is None
    assert "fork" in result.message
    mock_gh.assert_not_called()


def test_funding_skipped_no_sponsors(tmp_path, monkeypatch):
    """Skip when owner has no GitHub Sponsors listing."""
    monkeypatch.chdir(tmp_path)
    with patch("repomatic.lint_repo.repo.gh_graphql") as mock_gh:
        mock_gh.return_value = _sponsors(has_sponsors=False)
        result = check_funding_file(
            _offline(repo="owner/repo", repo_object={"fork": False})
        )
    assert result.passed is None
    assert "no GitHub Sponsors" in result.message


@pytest.mark.parametrize(
    ("repo_object", "graphql_error"),
    (
        pytest.param(None, None, id="unreadable-repository"),
        pytest.param({"fork": False}, GhCommandError("boom"), id="unreadable-owner"),
    ),
)
def test_funding_unreadable_payload(tmp_path, monkeypatch, repo_object, graphql_error):
    """Skip gracefully when the GitHub API cannot be read."""
    monkeypatch.chdir(tmp_path)
    with patch("repomatic.lint_repo.repo.gh_graphql", side_effect=graphql_error):
        result = check_funding_file(
            _offline(repo="owner/repo", repo_object=repo_object)
        )
    assert result.passed is None
    assert "skipped" in result.message


@pytest.mark.parametrize(
    ("names", "passed", "needles"),
    (
        pytest.param(("AGENTS.md",), True, ("named AGENTS.md",), id="agents"),
        pytest.param((), None, ("skipped",), id="no-instructions-file"),
        pytest.param(
            ("claude.md",),
            False,
            ("claude.md is the retired name", "Rename it to AGENTS.md"),
            id="retired",
        ),
        pytest.param(
            ("CLAUDE.md",),
            False,
            ("CLAUDE.md is the retired name",),
            id="retired-uppercase",
        ),
        pytest.param(
            ("AGENTS.md", "claude.md"),
            False,
            ("claude.md stands beside AGENTS.md", "Merge the rules"),
            id="beside",
        ),
        pytest.param(("agents.md",), False, ("not spelled AGENTS.md",), id="miscased"),
    ),
)
def test_instructions_file_name(tmp_path, monkeypatch, names, passed, needles):
    """Report a retired `claude.md` or a wrong case in place of `AGENTS.md`."""
    monkeypatch.chdir(tmp_path)
    for name in names:
        (tmp_path / name).write_text("# Rules\n", encoding="UTF-8")
    result = check_instructions_file_name(LintContext())
    assert result.passed is passed
    for needle in needles:
        assert needle in result.message


def test_instructions_file_name_warns_without_a_repository():
    """The check reads the root of the tree: it needs no repository and never fails."""
    check = _roster_check("instructions-file-name")
    assert check.fatal is False
    assert check.applies(LintContext()) is True


def _fruit_history(repository: Path) -> str:
    """Commit two fruits to *repository*, and return the SHA of the second commit."""
    seed_commit(repository, "fruits.txt", "apple\n", "Add apple")
    seed_commit(repository, "fruits.txt", "apple\nbanana\n", "Add banana")
    return run_git("rev-parse", "HEAD", cwd=repository).strip()


@pytest.mark.parametrize(
    ("entry", "exit_code"),
    (
        pytest.param("{unknown}", 0, id="unknown-sha-is-skipped"),
        pytest.param("{unknown:.12}", 128, id="abbreviated-sha-stops-blame"),
    ),
)
def test_git_blame_reads_ignore_revs_as_the_check_assumes(
    hermetic_git, git_repository, entry, exit_code
):
    """Git stops on an entry that is not a full SHA, and skips an unknown one.

    The severity of the `blame-ignore-revs` check rests on both behaviors, so
    the suite holds git to them.
    """
    head = _fruit_history(git_repository)
    (git_repository / ".git-blame-ignore-revs").write_text(
        entry.format(unknown="f" * len(head)) + "\n", encoding="UTF-8"
    )
    result = subprocess.run(
        [
            "git",
            "-c",
            "blame.ignoreRevsFile=.git-blame-ignore-revs",
            "blame",
            "--",
            "fruits.txt",
        ],
        cwd=git_repository,
        capture_output=True,
        text=True,
        encoding="UTF-8",
        check=False,
    )
    assert result.returncode == exit_code, result.stderr


@pytest.mark.parametrize(
    ("content", "passed", "needles"),
    (
        pytest.param(
            "# Reformat\n{head}  # banana\n",
            True,
            ("every entry names a commit",),
            id="ok",
        ),
        pytest.param(
            "{head}\n{head:.12}\nmain\n",
            False,
            ("not a full commit SHA", "line 2 ({head:.12})", "line 3 (main)"),
            id="unreadable-entries",
        ),
        pytest.param(
            "{head}\n{unknown}\n",
            False,
            ("no commit of the history has this SHA", "line 2 ({unknown})"),
            id="sha-outside-the-history",
        ),
    ),
)
def test_blame_ignore_revs(
    hermetic_git, git_repository, monkeypatch, content, passed, needles
):
    """Each entry must be the full SHA of a commit that HEAD reaches."""
    head = _fruit_history(git_repository)
    values = {"head": head, "unknown": "f" * len(head)}
    (git_repository / ".git-blame-ignore-revs").write_text(
        content.format(**values), encoding="UTF-8"
    )
    monkeypatch.chdir(git_repository)

    result = check_blame_ignore_revs(LintContext())

    assert result.passed is passed
    for needle in needles:
        assert needle.format(**values) in result.message


def test_blame_ignore_revs_skips_the_history_of_a_shallow_clone(
    hermetic_git, git_repository, monkeypatch
):
    """A shallow clone holds too little history to tell a missing commit."""
    clone, shas = make_shallow_clone(git_repository)
    (clone / ".git-blame-ignore-revs").write_text(f"{shas[0]}\n", encoding="UTF-8")
    monkeypatch.chdir(clone)

    result = check_blame_ignore_revs(LintContext())

    assert result.passed is None
    assert "shallow clone" in result.message


def test_blame_ignore_revs_is_fatal_and_needs_the_file(tmp_path, monkeypatch):
    """The check fails the command, and runs only where the file exists."""
    check = _roster_check("blame-ignore-revs")
    monkeypatch.chdir(tmp_path)
    assert check.fatal is True
    assert check.applies(LintContext()) is False
    (tmp_path / ".git-blame-ignore-revs").write_text("", encoding="UTF-8")
    assert check.applies(LintContext()) is True


@pytest.mark.parametrize(
    ("workflow", "expect_fail", "needle"),
    [
        pytest.param(
            "on: push\n"
            "permissions: {}\n"
            "jobs:\n"
            "  build:\n"
            "    uses: ./.github/workflows/_build.yaml\n",
            True,
            "`build`",
            id="starved-reusable-call",
        ),
        pytest.param(
            "on: push\n"
            "permissions: {}\n"
            "jobs:\n"
            "  build:\n"
            "    uses: ./.github/workflows/_build.yaml\n"
            "    permissions:\n"
            "      contents: write\n",
            False,
            None,
            id="granted-reusable-call",
        ),
        pytest.param(
            "on: push\njobs:\n  build:\n    uses: ./.github/workflows/_build.yaml\n",
            True,
            "read-only on a new repository",
            id="reusable-call-repo-default",
        ),
        pytest.param(
            "on: push\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-24.04\n"
            "    steps:\n"
            "      - run: echo apricot\n",
            True,
            "top-level `permissions`",
            id="custom-steps-missing-key",
        ),
        pytest.param(
            "on: push\n"
            "permissions: {}\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-24.04\n"
            "    steps:\n"
            "      - uses: actions/checkout@v7\n",
            True,
            "no `contents` scope",
            id="starved-checkout",
        ),
        pytest.param(
            "on: push\n"
            "permissions: {}\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-24.04\n"
            "    permissions:\n"
            "      contents: read\n"
            "    steps:\n"
            "      - uses: actions/checkout@v7\n",
            False,
            None,
            id="granted-checkout",
        ),
        pytest.param(
            "on: push\n"
            "permissions: {}\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-24.04\n"
            "    steps:\n"
            "      - uses: actions/checkout@v7\n"
            "        with:\n"
            "          token: ${{ secrets.APRICOT_TOKEN }}\n",
            False,
            None,
            id="checkout-with-own-token",
        ),
    ],
)
def test_workflow_permissions(tmp_path, monkeypatch, workflow, expect_fail, needle):
    """Flag starved reusable calls and custom-step workflows missing the key."""
    monkeypatch.chdir(tmp_path)
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yaml").write_text(workflow, encoding="UTF-8")
    failures = [
        r for r in check_workflow_permissions(LintContext()) if r.passed is False
    ]
    if expect_fail:
        assert failures
        assert any(needle in r.message for r in failures)
    else:
        assert not failures


def test_workflow_permissions_skip_without_workflows(tmp_path, monkeypatch):
    """A repository holding no workflow has nothing to report on."""
    monkeypatch.chdir(tmp_path)
    (result,) = check_workflow_permissions(LintContext())
    assert result.passed is None
    assert "no workflows" in result.message


# --- Repository-local PR body template check unit tests ---


CANONICAL_TEMPLATE_PATH = ".github/pr-templates/sync-fruit-basket.md"
"""Where a repository-local PR body template is expected to live."""

CONFORMING_TEMPLATE = "---\ntitle: Sync fruit basket\nfooter: false\n---\n\nBody.\n"
"""A template passing every frontmatter rule."""


def _write_template_case(root, arg_path, file_path, body):
    """Write a workflow referencing *arg_path*, and *body* at *file_path*.

    :param root: Repository root to populate.
    :param arg_path: Path the workflow passes to `--template-file`.
    :param file_path: Where the template is actually written, or `None` to
        leave the referenced path dangling.
    :param body: Template content.
    """
    workflows = root / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "autofix.yaml").write_text(
        "on: push\n"
        "permissions: {}\n"
        "jobs:\n"
        "  sync-fruit-basket:\n"
        "    runs-on: ubuntu-slim\n"
        "    steps:\n"
        "      - run: >\n"
        "          repomatic pr-sync\n"
        f"          --template-file {arg_path}\n",
        encoding="UTF-8",
    )
    if file_path is not None:
        target = root / file_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="UTF-8")


@pytest.mark.parametrize(
    ("arg_path", "file_path", "body", "needle"),
    [
        pytest.param(
            CANONICAL_TEMPLATE_PATH,
            CANONICAL_TEMPLATE_PATH,
            CONFORMING_TEMPLATE,
            None,
            id="conforming",
        ),
        pytest.param(
            ".github/pr-templates/sync-fruit-baskets.md",
            CANONICAL_TEMPLATE_PATH,
            CONFORMING_TEMPLATE,
            "does not exist",
            id="dangling-reference",
        ),
        pytest.param(
            ".github/pr-sync-fruit-basket.md",
            ".github/pr-sync-fruit-basket.md",
            CONFORMING_TEMPLATE,
            "outside",
            id="flat-github-dir",
        ),
        pytest.param(
            "pr-templates/sync-fruit-basket.md",
            "pr-templates/sync-fruit-basket.md",
            CONFORMING_TEMPLATE,
            "outside",
            id="repo-root-dir",
        ),
        pytest.param(
            CANONICAL_TEMPLATE_PATH,
            CANONICAL_TEMPLATE_PATH,
            "---\nfooter: false\n---\n\nBody.\n",
            "`title`",
            id="no-title",
        ),
        pytest.param(
            CANONICAL_TEMPLATE_PATH,
            CANONICAL_TEMPLATE_PATH,
            "---\ntitle: Sync fruit basket\nfooter: 'false'\n---\n\nBody.\n",
            # The renderer honors the quoted spelling, so the check must too.
            None,
            id="quoted-footer",
        ),
        pytest.param(
            CANONICAL_TEMPLATE_PATH,
            CANONICAL_TEMPLATE_PATH,
            "---\ntitle: Sync fruit basket\nfooter: 'False'\n---\n\nBody.\n",
            "keeps the attribution footer",
            id="capitalized-footer",
        ),
        pytest.param(
            CANONICAL_TEMPLATE_PATH,
            CANONICAL_TEMPLATE_PATH,
            "---\ntitle: Sync fruit basket\n---\n\nBody.\n",
            "no `footer` field",
            id="missing-footer",
        ),
    ],
)
def test_pr_templates(tmp_path, monkeypatch, arg_path, file_path, body, needle):
    """Flag misplaced, missing, and malformed repository-local PR templates."""
    monkeypatch.chdir(tmp_path)
    _write_template_case(tmp_path, arg_path, file_path, body)
    failures = [r for r in check_pr_templates(LintContext()) if r.passed is False]
    if needle is None:
        assert not failures
    else:
        assert any(needle in r.message for r in failures)


def test_pr_templates_equals_form(tmp_path, monkeypatch):
    """`--template-file=path` is matched the same as the space-separated form."""
    monkeypatch.chdir(tmp_path)
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "autofix.yaml").write_text(
        "on: push\n"
        "jobs:\n"
        "  sync-fruit-basket:\n"
        "    steps:\n"
        "      - run: repomatic pr-sync"
        " --template-file=.github/pr-sync-fruit-basket.md\n",
        encoding="UTF-8",
    )
    (tmp_path / ".github" / "pr-sync-fruit-basket.md").write_text(
        CONFORMING_TEMPLATE, encoding="UTF-8"
    )
    failures = [r for r in check_pr_templates(LintContext()) if r.passed is False]
    assert any("outside" in r.message for r in failures)


def test_pr_templates_referenced_and_on_disk_reported_once(tmp_path, monkeypatch):
    """A template both referenced and on disk is one candidate, not two.

    A workflow always spells the path with `/`, while the directory glob
    yields the native separator, so a naive union of the two reports the same
    template twice on Windows, the second time without its referencing
    workflow.
    """
    monkeypatch.chdir(tmp_path)
    _write_template_case(
        tmp_path, CANONICAL_TEMPLATE_PATH, CANONICAL_TEMPLATE_PATH, CONFORMING_TEMPLATE
    )
    assert [r.message for r in check_pr_templates(LintContext())] == [
        f"PR template `{CANONICAL_TEMPLATE_PATH}`: conforms."
    ]


def test_pr_templates_unreferenced_still_checked(tmp_path, monkeypatch):
    """A template no workflow names is still validated, so drift stays visible."""
    monkeypatch.chdir(tmp_path)
    template = tmp_path / CANONICAL_TEMPLATE_PATH
    template.parent.mkdir(parents=True)
    template.write_text("---\ntitle: Sync fruit basket\n---\n", encoding="UTF-8")
    failures = [r for r in check_pr_templates(LintContext()) if r.passed is False]
    assert any("no `footer` field" in r.message for r in failures)


@pytest.mark.parametrize(
    "make_workflows_dir",
    [
        pytest.param(False, id="no-workflow-dir"),
        pytest.param(True, id="nothing-to-check"),
    ],
)
def test_pr_templates_skipped(tmp_path, monkeypatch, make_workflows_dir):
    """Skip cleanly when there is no workflow directory, or nothing to check."""
    monkeypatch.chdir(tmp_path)
    if make_workflows_dir:
        (tmp_path / ".github" / "workflows").mkdir(parents=True)
    results = check_pr_templates(LintContext())
    assert all(r.passed is None for r in results)
    assert any("no repository-local templates" in r.message for r in results)


# --- Stale draft releases check unit tests ---


@pytest.mark.parametrize(
    "runs",
    (
        pytest.param([{"databaseId": 41, "status": "completed"}], id="finished"),
        pytest.param(None, id="unreadable"),
    ),
)
def test_stale_drafts_detected(runs):
    """Warn about draft releases that are not dev pre-releases.

    The warning stands when every release run is finished, and when the runs
    cannot be read.
    """
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.side_effect = [
            [
                {"tagName": "v6.1.2", "isDraft": True},
                {"tagName": "v6.2.0", "isDraft": False},
                {"tagName": "v6.3.0.dev0", "isDraft": True},
            ],
            runs,
        ]
        result = check_stale_draft_releases(LintContext(repo="owner/repo"))
    assert result.passed is False
    assert "v6.1.2" in result.message
    assert "v6.3.0.dev0" not in result.message
    # The listing names its limit: `gh release list` stops at 30 otherwise.
    args = mock_gh.call_args_list[0].args[0]
    assert args[args.index("--limit") + 1] == str(RELEASE_LIST_LIMIT)


def test_stale_drafts_skipped_while_a_release_run_is_unfinished():
    """A draft that an unfinished release run can still publish is no leftover."""
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.side_effect = [
            [{"tagName": "v6.1.2", "isDraft": True}],
            [
                {"databaseId": 42, "status": "in_progress"},
                {"databaseId": 41, "status": "completed"},
            ],
        ]
        result = check_stale_draft_releases(LintContext(repo="owner/repo"))
    assert result.passed is None
    assert "release run 42 is unfinished" in result.message
    assert "v6.1.2" in result.message
    args = mock_gh.call_args_list[1].args[0]
    assert args[args.index("--workflow") + 1] == RELEASE_WORKFLOW


def test_stale_drafts_none():
    """No warning when only dev pre-release drafts exist."""
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.return_value = [
            {"tagName": "v6.2.0", "isDraft": False},
            {"tagName": "v6.3.0.dev0", "isDraft": True},
        ]
        result = check_stale_draft_releases(LintContext(repo="owner/repo"))
    assert result.passed is True
    assert "No stale" in result.message


def test_stale_drafts_unreadable_payload():
    """Skip gracefully when the release list cannot be read."""
    with patch("repomatic.lint_repo.repo.gh_json", return_value=None):
        result = check_stale_draft_releases(LintContext(repo="owner/repo"))
    assert result.passed is None
    assert "skipped" in result.message


def test_stale_drafts_multiple():
    """List all stale draft tags in the warning."""
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.side_effect = [
            [
                {"tagName": "v6.1.2", "isDraft": True},
                {"tagName": "v6.2.0-rc1", "isDraft": True},
            ],
            [],
        ]
        result = check_stale_draft_releases(LintContext(repo="owner/repo"))
    assert result.passed is False
    assert "v6.1.2" in result.message
    assert "v6.2.0-rc1" in result.message


# --- Install guide download URL check unit tests ---


def _write_install_guide(root: Path, body: str) -> None:
    """Materialize an install guide under *root*, directories included."""
    guide = root / INSTALL_GUIDE_PATH
    guide.parent.mkdir(parents=True, exist_ok=True)
    guide.write_text(body, encoding="UTF-8")


GUIDE_WITH_DOWNLOADS = (
    "[Download `papaya-1.2.3-linux-x64.bin`]"
    "(https://github.com/owner/repo/releases/download/v1.2.3/"
    "papaya-1.2.3-linux-x64.bin)\n"
    "[Download `papaya-1.2.3-macos-arm64.bin`]"
    "(https://github.com/owner/repo/releases/download/v1.2.3/"
    "papaya-1.2.3-macos-arm64.bin)\n"
)

GUIDE_CONTEXT = LintContext(repo="owner/repo")
"""The context the install guide checks read, a repository and nothing else."""


def test_install_guide_downloads_all_present(tmp_path, monkeypatch):
    """Pass when every referenced file is attached to its release."""
    monkeypatch.chdir(tmp_path)
    _write_install_guide(tmp_path, GUIDE_WITH_DOWNLOADS)
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.return_value = {
            "assets": [
                {"name": "papaya-1.2.3-linux-x64.bin"},
                {"name": "papaya-1.2.3-macos-arm64.bin"},
            ]
        }
        result = check_install_guide_downloads(GUIDE_CONTEXT)
    assert result.passed is True


GUIDE_WITH_LATEST_ALIAS = (
    "$ curl --fail --remote-name "
    "https://github.com/owner/repo/releases/latest/download/papaya-macos-x64.bin\n"
)


def test_install_guide_downloads_latest_alias_present(tmp_path, monkeypatch):
    """Check a versionless alias against the latest release, with no tag."""
    monkeypatch.chdir(tmp_path)
    _write_install_guide(tmp_path, GUIDE_WITH_LATEST_ALIAS)
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.return_value = {"assets": [{"name": "papaya-macos-x64.bin"}]}
        result = check_install_guide_downloads(GUIDE_CONTEXT)
    assert result.passed is True
    # No tag argument: `gh release view` then reads the latest release,
    # which is what the alias URL redirects to.
    assert mock_gh.call_args.args[0] == [
        "release",
        "view",
        "--json",
        "assets",
        "--repo",
        "owner/repo",
    ]


def test_install_guide_downloads_latest_alias_renamed(tmp_path, monkeypatch):
    """Warn on an alias naming a file the latest release renamed away.

    This is the `meta-package-manager` shape: binaries went from `mpm-*` to
    `meta-package-manager-*` in `7.0.0`, and nothing rewrites an alias URL, so
    the guide kept advertising a 404 across six releases.
    """
    monkeypatch.chdir(tmp_path)
    _write_install_guide(tmp_path, GUIDE_WITH_LATEST_ALIAS)
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.return_value = {"assets": [{"name": "papaya-fruit-macos-x64.bin"}]}
        result = check_install_guide_downloads(GUIDE_CONTEXT)
    assert result.passed is False
    assert "latest/papaya-macos-x64.bin" in result.message


def test_install_guide_downloads_missing_asset(tmp_path, monkeypatch):
    """Warn naming each referenced file the release does not carry."""
    monkeypatch.chdir(tmp_path)
    _write_install_guide(tmp_path, GUIDE_WITH_DOWNLOADS)
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.return_value = {"assets": [{"name": "papaya-1.2.3-linux-x64.bin"}]}
        result = check_install_guide_downloads(GUIDE_CONTEXT)
    assert result.passed is False
    assert "v1.2.3/papaya-1.2.3-macos-arm64.bin" in result.message
    # The healthy link is not reported as a problem.
    assert "v1.2.3/papaya-1.2.3-linux-x64.bin" not in result.message


def test_install_guide_downloads_release_without_assets(tmp_path, monkeypatch):
    """A release carrying no assets at all reports every referenced file.

    This is the `7.7.0` shape: the release published, so the API answers, but
    the binary upload never ran.
    """
    monkeypatch.chdir(tmp_path)
    _write_install_guide(tmp_path, GUIDE_WITH_DOWNLOADS)
    with patch("repomatic.lint_repo.repo.gh_json", return_value={"assets": []}):
        result = check_install_guide_downloads(GUIDE_CONTEXT)
    assert result.passed is False
    assert "2 missing release file(s)" in result.message


@pytest.mark.parametrize(
    ("body", "needle"),
    (
        pytest.param(None, "no install guide", id="no-guide"),
        pytest.param(
            "Install it with `uv tool install papaya`.", "no release", id="no-urls"
        ),
    ),
)
def test_install_guide_downloads_skipped(tmp_path, monkeypatch, body, needle):
    """Skip when there is no guide, or no download URL to verify."""
    monkeypatch.chdir(tmp_path)
    if body is not None:
        _write_install_guide(tmp_path, body)
    result = check_install_guide_downloads(GUIDE_CONTEXT)
    assert result.passed is None
    assert needle in result.message


def test_install_guide_downloads_unreadable_release(tmp_path, monkeypatch):
    """Skip rather than warn when the release cannot be read.

    A transient API failure must not be reported as a broken install guide.
    """
    monkeypatch.chdir(tmp_path)
    _write_install_guide(tmp_path, GUIDE_WITH_DOWNLOADS)
    with patch("repomatic.lint_repo.repo.gh_json", return_value=None):
        result = check_install_guide_downloads(GUIDE_CONTEXT)
    assert result.passed is None
    assert "skipped" in result.message


# --- SHA pinning required check unit tests ---


SETTINGS_CONTEXT = LintContext(repo="owner/repo")
"""The context the repository-setting checks read, a repository and nothing else."""


def test_sha_pinning_required_enabled():
    """Pass when the repository requires SHA pinning for Actions."""
    with patch("repomatic.lint_repo.settings.gh_json") as mock_gh:
        mock_gh.return_value = {
            "enabled": True,
            "allowed_actions": "all",
            "sha_pinning_required": True,
        }
        result = check_sha_pinning_required(SETTINGS_CONTEXT)
    assert result.passed is True
    assert "enabled" in result.message


def test_sha_pinning_required_disabled():
    """Warn with a fix link when SHA pinning is not required."""
    with patch("repomatic.lint_repo.settings.gh_json") as mock_gh:
        mock_gh.return_value = {
            "enabled": True,
            "allowed_actions": "all",
            "sha_pinning_required": False,
        }
        result = check_sha_pinning_required(SETTINGS_CONTEXT)
    assert result.passed is False
    assert "owner/repo/settings/actions" in result.message


def test_sha_pinning_required_unreadable_payload():
    """Skip gracefully when the permissions payload cannot be read."""
    with patch("repomatic.lint_repo.settings.gh_json", return_value=None):
        result = check_sha_pinning_required(SETTINGS_CONTEXT)
    assert result.passed is None
    assert "skipped" in result.message


# --- PAT checks in the roster ---


def test_pat_checks_skipped_without_pat():
    """The PAT checks report one skip line when no PAT is configured."""
    (result,) = _findings(LintContext(has_pat=False))["pat-permissions"]
    assert result.passed is None
    assert "skipped (no REPOMATIC_PAT)" in result.message


def test_pat_checks_need_a_repository_to_probe():
    """A PAT with no repository to probe reports nothing, rather than a pass."""
    assert list(check_pat_permissions(LintContext(has_pat=True))) == []


def test_pat_checks_all_pass():
    """Every probe's own success message reaches the report."""
    with patch(
        "repomatic.lint_repo.context.check_all_pat_permissions",
        return_value=pat_results(),
    ):
        results = list(
            check_pat_permissions(LintContext(repo="owner/repo", has_pat=True))
        )
    messages = [result.message for result in results]
    assert all(result.passed for result in results)
    assert "Contents: token has access" in messages
    assert "Issues: token has access" in messages
    assert "Pull requests: token has access" in messages
    assert "Dependabot alerts: token has access, alerts enabled" in messages


def test_pat_checks_fail_on_missing_permission():
    """A missing permission fails the run."""
    ctx = LintContext(repo="owner/repo", has_pat=True)
    ctx.__dict__["pat_permissions"] = pat_results(
        contents=(False, "Cannot access repository contents."),
        vulnerability_alerts=(
            False,
            "Token lacks 'Dependabot alerts: Read-only' permission.",
        ),
    )
    ctx.__dict__["pat_scope"] = CheckResult(True, "PAT scope: limited.")
    assert _fails(ctx)
    failed = [r for r in _findings(ctx)["pat-permissions"] if r.passed is False]
    assert [r.message for r in failed] == [
        "Cannot access repository contents.",
        "Token lacks 'Dependabot alerts: Read-only' permission.",
    ]


def test_pat_scope_reads_the_shared_probe():
    """The roster reads the scope probe the setup guide reads too, once."""
    overscoped = CheckResult(False, "PAT also has access to orchard/cherry.")
    ctx = LintContext(repo="orchard/apricot", has_pat=True)
    with patch(
        "repomatic.lint_repo.context.check_pat_repository_scope",
        return_value=overscoped,
    ) as probe:
        assert check_pat_scope(ctx) == overscoped
        assert ctx.pat_scope == overscoped
    probe.assert_called_once_with("orchard/apricot")


def test_pat_permission_entry_names_every_probe():
    """The help and the docs list the permissions the probes cover, all of them."""
    check = _roster_check("pat-permissions")
    for probe in PAT_PERMISSION_PROBES:
        assert probe.name in check.summary
        assert probe.name in check.description


def test_bootstrap_entry_names_every_seeded_section():
    """The docs list every tool section `init` seeds once."""
    description = _roster_check("bootstrap-config-drift").description
    for comp in SyncMode.BOOTSTRAP.components():
        assert f"`[{comp.tool_section}]`" in description


# --- PyPI Trusted Publisher check unit tests ---


PUBLISHER_CONTEXT = LintContext(repo="owner/cherries", package_name="cherries")
"""A published package whose Trusted Publisher entry the tests below probe."""


def test_pypi_trusted_publisher_no_release():
    """Skip when the package has no published version."""
    with patch(
        "repomatic.lint_repo.settings.get_latest_release_file",
        return_value=None,
    ):
        passed, msg = check_pypi_trusted_publisher(PUBLISHER_CONTEXT)
    assert passed is None
    assert "no released version" in msg
    assert "cherries" in msg


def test_pypi_trusted_publisher_no_provenance():
    """Indeterminate when provenance fetch fails (pre-OIDC release)."""
    with (
        patch(
            "repomatic.lint_repo.settings.get_latest_release_file",
            return_value=("1.2.3", "cherries-1.2.3-py3-none-any.whl"),
        ),
        patch(
            "repomatic.lint_repo.settings.get_trusted_publishers",
            return_value=None,
        ),
    ):
        passed, msg = check_pypi_trusted_publisher(PUBLISHER_CONTEXT)
    assert passed is None
    assert "no provenance" in msg
    assert "API token" in msg


def test_pypi_trusted_publisher_empty_bundles():
    """Indeterminate when provenance contains no publisher bundles."""
    with (
        patch(
            "repomatic.lint_repo.settings.get_latest_release_file",
            return_value=("1.2.3", "cherries-1.2.3-py3-none-any.whl"),
        ),
        patch(
            "repomatic.lint_repo.settings.get_trusted_publishers",
            return_value=[],
        ),
    ):
        passed, msg = check_pypi_trusted_publisher(PUBLISHER_CONTEXT)
    assert passed is None
    assert "no publisher bundles" in msg


def test_pypi_trusted_publisher_match():
    """Pass when a publisher bundle names this repo and `release.yaml`."""
    with (
        patch(
            "repomatic.lint_repo.settings.get_latest_release_file",
            return_value=("1.2.3", "cherries-1.2.3-py3-none-any.whl"),
        ),
        patch(
            "repomatic.lint_repo.settings.get_trusted_publishers",
            return_value=[
                TrustedPublisher(
                    kind="GitHub",
                    repository="owner/cherries",
                    workflow="release.yaml",
                    environment=None,
                ),
            ],
        ),
    ):
        passed, msg = check_pypi_trusted_publisher(PUBLISHER_CONTEXT)
    assert passed is True
    assert "matches" in msg
    assert "owner/cherries" in msg


def test_pypi_trusted_publisher_workflow_mismatch():
    """Fail when provenance names a different workflow."""
    with (
        patch(
            "repomatic.lint_repo.settings.get_latest_release_file",
            return_value=("1.2.3", "cherries-1.2.3-py3-none-any.whl"),
        ),
        patch(
            "repomatic.lint_repo.settings.get_trusted_publishers",
            return_value=[
                TrustedPublisher(
                    kind="GitHub",
                    repository="owner/cherries",
                    workflow="publish.yaml",
                    environment=None,
                ),
            ],
        ),
    ):
        passed, msg = check_pypi_trusted_publisher(PUBLISHER_CONTEXT)
    assert passed is False
    assert "mismatch" in msg
    assert "publish.yaml" in msg
    assert "https://pypi.org/manage/project/cherries/settings/publishing/" in msg


def test_pypi_trusted_publisher_repository_mismatch():
    """Fail when provenance names a different repository (like the upstream one)."""
    with (
        patch(
            "repomatic.lint_repo.settings.get_latest_release_file",
            return_value=("1.2.3", "cherries-1.2.3-py3-none-any.whl"),
        ),
        patch(
            "repomatic.lint_repo.settings.get_trusted_publishers",
            return_value=[
                TrustedPublisher(
                    kind="GitHub",
                    repository="upstream/orchard",
                    workflow="release.yaml",
                    environment=None,
                ),
            ],
        ),
    ):
        passed, msg = check_pypi_trusted_publisher(PUBLISHER_CONTEXT)
    assert passed is False
    assert "upstream/orchard" in msg


def test_pypi_trusted_publisher_queries_the_canonical_name():
    """PyPI is asked about the name it files the project under, not the raw one.

    `[project] name = "Fig_Tree"` is published as `fig-tree`, the form the
    settings page and the setup guide use too.
    """
    ctx = LintContext(repo="owner/fig-tree", package_name="Fig_Tree")
    with (
        patch(
            "repomatic.lint_repo.settings.get_latest_release_file",
            return_value=("1.2.3", "fig_tree-1.2.3-py3-none-any.whl"),
        ) as latest,
        patch(
            "repomatic.lint_repo.settings.get_trusted_publishers",
            return_value=[
                TrustedPublisher(
                    kind="GitHub",
                    repository="upstream/orchard",
                    workflow="release.yaml",
                    environment=None,
                ),
            ],
        ) as publishers,
    ):
        passed, msg = check_pypi_trusted_publisher(ctx)
    latest.assert_called_once_with("fig-tree")
    publishers.assert_called_once_with(
        "fig-tree", "1.2.3", "fig_tree-1.2.3-py3-none-any.whl"
    )
    assert passed is False
    assert "https://pypi.org/manage/project/fig-tree/settings/publishing/" in msg


@pytest.mark.parametrize(
    ("fields", "applies"),
    (
        pytest.param({"is_package": True}, True, id="package"),
        pytest.param({"is_package": False}, False, id="virtual-project"),
        pytest.param({"is_package": True, "package_name": None}, False, id="no-name"),
    ),
)
def test_pypi_trusted_publisher_gated_on_a_published_package(fields, applies):
    """A uv virtual project shares its `[project] name`, and publishes nothing."""
    check = _roster_check("pypi-trusted-publisher")
    base: dict[str, Any] = {"repo": "owner/cherries", "package_name": "cherries"}
    assert check.applies(LintContext(**(base | fields))) is applies


@pytest.mark.parametrize(
    ("has_changelog", "applies"),
    (
        pytest.param(True, True, id="publishes-releases"),
        pytest.param(False, False, id="no-changelog"),
    ),
)
def test_immutable_releases_gated_on_the_changelog(has_changelog, applies):
    """The setup guide and the lint gate the immutable releases step alike.

    The release workflow publishes a GitHub release for any project holding a
    changelog, Python package or not, so the changelog is the gate.
    """
    check = _roster_check("immutable-releases")
    ctx = LintContext(repo="owner/repo", has_changelog=has_changelog)
    assert check.applies(ctx) is applies


@pytest.mark.parametrize(
    ("runner", "stale"),
    [
        pytest.param("macos-15-intel", True, id="renamed-runner"),
        # Must be a value the test axes actually carry: `ubuntu-slim` is a known
        # runner but no longer a matrix cell, so excluding it would be stale.
        pytest.param("ubuntu-26.04-arm", False, id="live-runner"),
    ],
)
def test_check_test_matrix_excludes(tmp_path, monkeypatch, runner, stale):
    """An exclude naming a runner the matrix no longer has is a warning."""
    metadata_from_pyproject(
        tmp_path,
        monkeypatch,
        '[project]\nname = "p"\nversion = "1.0.0"\n\n'
        "[tool.repomatic.test-matrix]\n"
        f'exclude = [{{os = "{runner}"}}]\n',
    )

    results = check_test_matrix_excludes(LintContext())
    if stale:
        assert any(r.passed is False and runner in r.message for r in results)
    else:
        assert all(r.passed is not False for r in results)


def test_check_test_matrix_excludes_names_only_the_stale_half(tmp_path, monkeypatch):
    """A partially stale exclude is reported by its stale values alone.

    Under `full-include` the emitted matrix is a flat job list whose
    `all_variations()` is empty, so its axes must come from elsewhere: read
    from there, every key of the entry would count as absent, and the message
    would blame the live half along with the stale one.
    """
    metadata_from_pyproject(
        tmp_path,
        monkeypatch,
        '[project]\nname = "p"\nversion = "1.0.0"\n\n'
        "[tool.repomatic.test-matrix]\n"
        'full-include = [{os = "ubuntu-26.04-arm", python-version = "3.10"}]\n'
        'exclude = [{os = "ubuntu-26.04", python-version = "9.99"}]\n',
    )

    results = check_test_matrix_excludes(LintContext())
    failures = [r for r in results if r.passed is False]
    assert len(failures) == 1
    # Only the value no axis carries is named as absent; the live runner half
    # appears in the quoted entry but never in the absent-values list.
    assert "({'python-version': '9.99'})" in failures[0].message


APRICOT_SOURCE = "https://github.com/apricot-org/apricot"
"""The source URL that the `apricot` package declares on PyPI in these tests."""

MERGED_PULL = {
    "state": "closed",
    "merged_at": "2026-11-30T10:00:00Z",
    "closed_at": "2026-11-30T10:00:00Z",
    "base": {"ref": "main"},
}
"""The answer of the pull request API for a merged pull request."""


def _pinned_matrix(*refs: str) -> LintContext:
    """A context whose full test matrix runs one `apricot-version` row per ref."""
    rows = [{"os": "ubuntu-26.04-arm", "apricot-version": ref} for ref in refs]
    return _offline(
        repo="owner/repo",
        config=Config(test_matrix=MatrixConfig(full_include=rows)),
    )


@pytest.mark.parametrize(
    ("value", "number"),
    (
        pytest.param("refs/pull/42/head", 42, id="head"),
        pytest.param("refs/pull/42/merge", 42, id="merge"),
        pytest.param("pull/7/head", 7, id="short-form"),
        pytest.param("refs/pull/0/head", None, id="pull-request-zero"),
        pytest.param("refs/pull/42/head/extra", None, id="trailing-part"),
        pytest.param("refs/heads/main", None, id="branch"),
        pytest.param("released", None, id="moving-value"),
    ),
)
def test_pull_request_ref_pattern(value, number):
    """Only a ref that GitHub serves for a pull request counts as a pin."""
    match = PULL_REQUEST_REF_RE.fullmatch(value)
    assert (int(match["number"]) if match else None) == number


def test_pull_request_pins_name_each_value_once():
    """A ref that several directives name is one pin, and other values are none."""
    test_matrix = MatrixConfig(
        full_include=[
            {"apricot-version": "refs/pull/42/head", "python-version": "3.15"},
            {"apricot-version": "refs/pull/42/head", "python-version": "3.15t"},
        ],
        unstable=[{"apricot-version": "refs/pull/42/head"}],
        variations={"plum-version": ["refs/pull/7/merge", "main"]},
    )
    assert pull_request_pins(test_matrix) == [
        PullRequestPin("apricot-version", "refs/pull/42/head", 42),
        PullRequestPin("plum-version", "refs/pull/7/merge", 7),
    ]


@pytest.mark.parametrize(
    ("source", "slug"),
    (
        pytest.param(APRICOT_SOURCE, "apricot-org/apricot", id="github-source"),
        pytest.param(None, None, id="no-github-source"),
    ),
)
def test_axis_repository_reads_the_package_source(source, slug):
    """The axis name gives the package, and its PyPI source URL the repository."""
    with patch(
        "repomatic.lint_repo.workflows.get_source_url", return_value=source
    ) as lookup:
        assert axis_repository("apricot-version") == slug
    lookup.assert_called_once_with("apricot")


@pytest.mark.parametrize("axis", ("os", "-version"))
def test_axis_repository_needs_a_package_axis(axis):
    """An axis that names no package is not looked up on PyPI."""
    with patch("repomatic.lint_repo.workflows.get_source_url") as lookup:
        assert axis_repository(axis) is None
    lookup.assert_not_called()


@pytest.mark.parametrize(
    ("pull", "passed", "fragment"),
    (
        pytest.param(
            {"state": "open", "merged_at": None},
            True,
            "follows the open pull request"
            " https://github.com/apricot-org/apricot/pull/42.",
            id="open",
        ),
        pytest.param(
            MERGED_PULL,
            False,
            "merged into `main` on 2026-11-30. Point the entries that name it at"
            " `main`, or drop them.",
            id="merged",
        ),
        pytest.param(
            {**MERGED_PULL, "base": None},
            False,
            "merged on 2026-11-30. Drop the entries that name it.",
            id="merged-into-an-unknown-branch",
        ),
        pytest.param(
            {"state": "closed", "merged_at": None, "closed_at": "2026-11-29T08:00:00Z"},
            False,
            "closed without a merge on 2026-11-29. Drop the entries that name it.",
            id="closed",
        ),
        pytest.param(
            None,
            None,
            "skipped for `apricot-version = refs/pull/42/head` (could not read"
            " https://github.com/apricot-org/apricot/pull/42).",
            id="unreadable",
        ),
        pytest.param({"message": "Not Found"}, None, "could not read", id="no-state"),
    ),
)
def test_check_test_matrix_pull_requests(pull, passed, fragment):
    """A pin passes while its pull request is open, and warns once it closes."""
    with (
        patch(
            "repomatic.lint_repo.workflows.get_source_url",
            return_value=APRICOT_SOURCE,
        ),
        patch("repomatic.lint_repo.workflows.gh_json", return_value=pull) as api,
    ):
        (result,) = check_test_matrix_pull_requests(_pinned_matrix("refs/pull/42/head"))
    api.assert_called_once_with(
        ["api", "repos/apricot-org/apricot/pulls/42"], soft=True
    )
    assert result.passed is passed
    assert "`apricot-version = refs/pull/42/head`" in result.message
    assert fragment in result.message


def test_check_test_matrix_pull_requests_skips_an_unknown_repository():
    """A pin whose axis has no known repository skips, and reads no pull request."""
    with (
        patch("repomatic.lint_repo.workflows.get_source_url", return_value=None),
        patch("repomatic.lint_repo.workflows.gh_json") as api,
    ):
        (result,) = check_test_matrix_pull_requests(_pinned_matrix("refs/pull/42/head"))
    api.assert_not_called()
    assert result.passed is None
    assert "no GitHub repository found for the `apricot-version` axis" in (
        result.message
    )


def test_check_test_matrix_pull_requests_skips_without_a_pin():
    """A matrix that follows no pull request has nothing to check."""
    (result,) = check_test_matrix_pull_requests(_pinned_matrix("released"))
    assert result.passed is None
    assert "no value follows a pull request" in result.message


@pytest.mark.parametrize(
    ("repo", "ref", "applies"),
    (
        pytest.param("owner/repo", "refs/pull/42/head", True, id="pin"),
        pytest.param(None, "refs/pull/42/head", False, id="no-repository"),
        pytest.param("owner/repo", "released", False, id="no-pin"),
    ),
)
def test_test_matrix_pull_requests_gate(repo, ref, applies):
    """The check runs with a repository and a pin, and stays silent otherwise."""
    ctx = _pinned_matrix(ref)
    ctx.repo = repo
    assert _roster_check("test-matrix-pull-requests").applies(ctx) is applies


def test_lint_repo_warns_on_a_pin_of_a_merged_pull_request():
    """A `lint-repo` run warns on a pin whose pull request merged, and stays green."""
    with (
        patch(
            "repomatic.lint_repo.workflows.get_source_url",
            return_value=APRICOT_SOURCE,
        ),
        patch("repomatic.lint_repo.workflows.gh_json", return_value=MERGED_PULL),
    ):
        findings = _findings(_pinned_matrix("refs/pull/42/head"))
    results = findings.get("test-matrix-pull-requests", [])
    assert [result.passed for result in results] == [False]
    check = _roster_check("test-matrix-pull-requests")
    assert not any(check.fails(result) for result in results)


def _write_project(tmp_path, monkeypatch, classifiers, requires_python=">= 3.11"):
    """Lay out a project declaring the given Python support, and chdir into it."""
    entries = "\n".join(
        f'  "Programming Language :: Python :: {c}",' for c in classifiers
    )
    metadata_from_pyproject(
        tmp_path,
        monkeypatch,
        '[project]\nname = "p"\nversion = "1.0.0"\n'
        f'requires-python = "{requires_python}"\n'
        f"classifiers = [\n{entries}\n]\n",
    )
    monkeypatch.chdir(tmp_path)


def _write_ci_workflow(tmp_path, body, name="ci.yaml"):
    """Materialize a workflow under *tmp_path*'s `.github/workflows/` directory.

    The checks under test discover workflows by globbing that directory, so the
    file has to sit at the conventional path rather than anywhere writable.
    """
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    (workflows / name).write_text(body, encoding="UTF-8")


_MATRIX = (
    "on: push\n"
    "jobs:\n"
    "  tests:\n"
    "    strategy:\n"
    "      matrix:\n"
    "        python-version: [{versions}]\n"
    "    runs-on: ubuntu-slim\n"
    "    steps:\n"
    "      - run: echo apricot\n"
)


def test_python_floor_disagreeing_with_classifiers(tmp_path, monkeypatch):
    """A floor below the lowest classifier misreports what installs."""
    _write_project(tmp_path, monkeypatch, ["3.11", "3.12"], requires_python=">= 3.9")
    results = check_python_version_consistency(LintContext())
    assert any(
        r.passed is False and "requires-python floor" in r.message for r in results
    )


def test_python_matrix_missing_an_advertised_boundary(tmp_path, monkeypatch):
    """Advertising a version the matrix never reaches is untested support."""
    _write_project(tmp_path, monkeypatch, ["3.11", "3.12", "3.13"])
    _write_ci_workflow(tmp_path, _MATRIX.format(versions='"3.11", "3.12"'))
    results = check_python_version_consistency(LintContext())
    assert any(r.passed is False and "3.13" in r.message for r in results)


def test_python_matrix_may_skip_intermediate_versions(tmp_path, monkeypatch):
    """Only the ends of the range are mandatory, to keep CI load a free choice."""
    _write_project(tmp_path, monkeypatch, ["3.11", "3.12", "3.13"])
    _write_ci_workflow(tmp_path, _MATRIX.format(versions='"3.11", "3.13"'))
    results = check_python_version_consistency(LintContext())
    assert all(r.passed is not False for r in results)


def test_python_matrix_testing_an_unadvertised_version(tmp_path, monkeypatch):
    """A released version tested but not advertised is support left unclaimed."""
    _write_project(tmp_path, monkeypatch, ["3.11", "3.12"])
    _write_ci_workflow(tmp_path, _MATRIX.format(versions='"3.11", "3.12", "3.13"'))
    results = check_python_version_consistency(LintContext())
    assert any(r.passed is False and "3.13" in r.message for r in results)


def test_python_matrix_tolerates_unreleased_versions(tmp_path, monkeypatch):
    """An in-development version cannot be advertised, so it is exempt."""
    unstable = min(UNSTABLE_PYTHON_VERSIONS)
    _write_project(tmp_path, monkeypatch, ["3.11", "3.12"])
    _write_ci_workflow(
        tmp_path, _MATRIX.format(versions=f'"3.11", "3.12", "{unstable}"')
    )
    results = check_python_version_consistency(LintContext())
    assert all(r.passed is not False for r in results)


def test_python_matrix_built_at_runtime_is_skipped(tmp_path, monkeypatch):
    """A `fromJSON` matrix is opaque, and its axes are canonical already."""
    _write_project(tmp_path, monkeypatch, ["3.11", "3.12"])
    _write_ci_workflow(
        tmp_path,
        "on: push\njobs:\n  tests:\n    strategy:\n"
        "      matrix: ${{ fromJSON(needs.metadata.outputs.metadata).test_matrix }}\n"
        "    runs-on: ubuntu-slim\n    steps:\n      - run: echo apricot\n",
    )
    results = check_python_version_consistency(LintContext())
    assert any(r.passed is None and "no literal axis" in r.message for r in results)


@pytest.mark.parametrize(
    ("runner", "expect_fail", "needle"),
    [
        pytest.param("ubuntu-latest", True, "repoints", id="floating-alias"),
        # A real GitHub image this project runs nothing on.
        pytest.param("ubuntu-22.04", True, "not one of the images", id="unknown-image"),
        # Retired from the fleet: it lost the A/B against the full image, so a
        # job still naming it is now drift rather than a deliberate choice.
        pytest.param("ubuntu-slim", True, "not one of the images", id="retired-image"),
        pytest.param("ubuntu-26.04", False, None, id="known-image"),
        pytest.param("${{ matrix.os }}", False, None, id="expression"),
    ],
)
def test_runner_images(runner, expect_fail, needle):
    """Floating aliases and off-axis images are flagged; expressions are not."""
    ctx = _workflows(
        ci=f"on: push\njobs:\n  build:\n    runs-on: {runner}\n"
        "    steps:\n      - run: echo apricot\n"
    )
    failures = [r for r in check_runner_images(ctx) if r.passed is False]
    if expect_fail:
        assert failures
        assert any(needle in r.message for r in failures)
    else:
        assert not failures


def test_runner_images_ignores_thin_callers():
    """A job with no steps delegates, and its runner is the callee's business."""
    ctx = _workflows(
        ci="on: push\njobs:\n  build:\n    uses: ./.github/workflows/_build.yaml\n"
    )
    assert all(r.passed is not False for r in check_runner_images(ctx))


@pytest.mark.parametrize(
    ("runner", "expected"),
    [
        # Kept on purpose, and recorded where `sync-runner-images` reads it.
        pytest.param("ubuntu-22.04", None, id="declined-off-axis-image"),
        # Declining a floating alias does not stop GitHub from repointing it.
        pytest.param("ubuntu-latest", False, id="declined-alias"),
    ],
)
def test_runner_images_declined(runner, expected):
    """A label in `sync-runner-images.ignore` is a decision, except an alias."""
    ctx = _workflows(
        ci=f"on: push\njobs:\n  build:\n    runs-on: {runner}\n"
        "    steps:\n      - run: echo apricot\n"
    )
    ctx.config = Config(sync_runner_images=SyncRunnerImagesConfig(ignore=[runner]))
    results = check_runner_images(ctx)
    assert [r.passed for r in results] == [expected]


# --- Thin caller and workflow dispatch checks ---


def _caller(workflow: str, ref: str = "v5.8.0", extra: str = "") -> str:
    """A one-job workflow calling the upstream *workflow* at *ref*."""
    return (
        f"---\njobs:\n  {workflow.removesuffix('.yaml')}:\n"
        f"    uses: {DEFAULT_REPO}/.github/workflows/{workflow}@{ref}\n{extra}"
    )


@pytest.mark.parametrize(
    ("body", "passed", "needle"),
    [
        pytest.param(
            '---\n"on":\n  workflow_dispatch:\n  push:\n', True, "has", id="present"
        ),
        pytest.param('---\n"on":\n  push:\n', False, "missing", id="absent"),
        pytest.param(
            "---\non: [push, workflow_dispatch]\n", True, "has", id="present-in-list"
        ),
    ],
)
def test_workflow_dispatch(body, passed, needle):
    """The `workflow_dispatch` check reports presence and absence."""
    (result,) = check_workflow_dispatch(_workflows(candidate=body))
    assert result.passed is passed
    assert needle in result.message


@pytest.mark.parametrize(
    "body",
    (
        pytest.param('---\n"on":\n  workflow_call:\n', id="reusable"),
        pytest.param("---\non: workflow_call\n", id="reusable-single-event"),
        pytest.param(
            '---\n"on":\n  pull_request:\n  workflow_call:\n', id="reusable-with-push"
        ),
        pytest.param(_caller("lint.yaml"), id="thin-caller"),
    ),
)
def test_workflow_dispatch_leaves_out_reusable_workflows_and_callers(body):
    """A reusable workflow starts as its callers decide, a thin caller as it calls."""
    (result,) = check_workflow_dispatch(_workflows(candidate=body))
    assert result.passed is None
    assert "no standalone workflow" in result.message


def test_workflow_dispatch_settled_in_this_repository():
    """This repository's own workflows carry the trigger, or are exempt from it.

    `_release-build.yaml`, `_release-engine.yaml` and `cancel-runs.yaml` lack
    a manual trigger on purpose, and `lint-repo` runs on every push here.
    """
    results = check_workflow_dispatch(LintContext())
    assert [r.message for r in results if r.passed is False] == []


# --- Checkout token checks ---


PAT_OPTION = "token: ${{ secrets.REPOMATIC_PAT || github.token }}"
"""The checkout option that stores the PAT."""


def _harvest_job(script: str, *options: str) -> str:
    """A one-job workflow that checks out with *options*, then runs *script*."""
    checkout = "      - uses: actions/checkout@v7\n"
    if options:
        checkout += "        with:\n"
        checkout += "".join(f"          {option}\n" for option in options)
    return (
        "---\non: workflow_dispatch\njobs:\n  harvest:\n    steps:\n"
        f"{checkout}      - run: uvx 'repomatic==9.0.0' {script}\n"
    )


@pytest.mark.parametrize(
    "script",
    (
        "pr-sync --branch harvest",
        "sync-deps --pr-sync",
        "bump-version --part minor",
    ),
)
def test_checkout_token_stored_for_no_push(script):
    """A stored PAT is flagged in a job whose only push takes `GH_TOKEN`."""
    ctx = _workflows(orchard=_harvest_job(script, PAT_OPTION))
    (result,) = check_checkout_token(ctx)
    assert result.passed is False
    assert result.message.startswith("orchard.yaml:harvest: ")


@pytest.mark.parametrize(
    "options",
    (
        pytest.param((), id="no-option"),
        pytest.param(("fetch-depth: 0",), id="no-token"),
        pytest.param(("token: ${{ github.token }}",), id="job-token"),
        pytest.param(("token: ${{secrets.GITHUB_TOKEN}}",), id="job-token-secret"),
        pytest.param((PAT_OPTION, "persist-credentials: false"), id="not-stored"),
        pytest.param((PAT_OPTION, "repository: plum/orchard"), id="other-repository"),
        pytest.param((PAT_OPTION, "submodules: true"), id="submodules"),
    ),
)
def test_checkout_token_accepts(options):
    """A checkout that stores no other token, or needs one to fetch, passes."""
    ctx = _workflows(orchard=_harvest_job("pr-sync --branch harvest", *options))
    (result,) = check_checkout_token(ctx)
    assert result.passed is True


@pytest.mark.parametrize(
    "script",
    (
        pytest.param("show-metadata", id="no-push"),
        pytest.param("git-tag --tag v1.0.0", id="tag-push"),
        pytest.param("pr-sync --branch harvest && git push origin plum", id="own-push"),
        pytest.param("pr-sync --branch harvest && git -C x push", id="own-push-option"),
    ),
)
def test_checkout_token_leaves_out_other_jobs(script):
    """A job that pushes with its checkout's token, or never pushes, is not judged."""
    ctx = _workflows(orchard=_harvest_job(script, PAT_OPTION))
    (result,) = check_checkout_token(ctx)
    assert result.passed is None


def test_checkout_token_settled_in_this_repository():
    """This repository's own workflows hold the rule they are checked against."""
    (result,) = check_checkout_token(LintContext())
    assert result.passed is True, result.message


# --- Workflow path filter checks ---


ORCHARD_TRACKED = (
    ".github/workflows/tests.yaml",
    "Package.swift",
    "Sources/Orchard/Apple.swift",
    "Tests/OrchardTests/AppleTests.swift",
    "recipes/pie.md",
)
"""The tracked files of a repository whose tests live in `Tests/`, not `tests/`."""

OWN_WORKFLOW = ".github/workflows/tests.yaml"
"""The path of the workflow that the path filter tests read."""


def _path_filter_context(
    paths: list[str] | None, stem: str = "tests", config: Config | None = None
) -> LintContext:
    """A context whose one workflow filters its `push` trigger on *paths*.

    :param paths: The `paths:` entries, or `None` for a trigger with no filter.
    :param stem: The name of the workflow file, without its extension.
    :param config: The `[tool.repomatic]` configuration, the default if `None`.
    """
    settings = {"branches": ["main"]}
    if paths is not None:
        settings["paths"] = paths
    ctx = _workflows(**{stem: yaml.safe_dump({"on": {"push": settings}, "jobs": {}})})
    ctx.__dict__["tracked_paths"] = ORCHARD_TRACKED
    ctx.config = config or Config()
    return ctx


@pytest.mark.parametrize(
    ("tracked", "matches"),
    (
        pytest.param(ORCHARD_TRACKED, [False, False], id="pyproject-untracked"),
        pytest.param(
            (*ORCHARD_TRACKED, "pyproject.toml"), [True, True], id="pyproject-tracked"
        ),
    ),
)
def test_path_filter_checks_catch_the_canonical_tests_filter(tracked, matches):
    """The canonical `tests.yaml` filter misses a `Tests/` folder.

    Synced into a repository whose tests live in `Tests/`, its `tests/**`,
    `pyproject.toml` and `uv.lock` entries match nothing, so only a change to
    the workflow file starts the workflow, which fails the run. Once
    `pyproject.toml` is tracked, a change to it starts the workflow too, and
    the case warning is what still names `tests/**`.
    """
    header = generate_workflow_header("tests.yaml", paths_spec=PathsSpec())
    ctx = _workflows(tests=f"{header}jobs: {{}}\n")
    ctx.__dict__["tracked_paths"] = tracked
    fatal = _roster_check("path-filter-matches")
    fatal_results = fatal.results(ctx)
    assert [r.passed for r in fatal_results] == matches
    assert any(fatal.fails(r) for r in fatal_results) is (False in matches)
    failures = [r.message for r in fatal_results if r.passed is False]
    assert all("(`tests/**`, `pyproject.toml`, `uv.lock`)" in m for m in failures)
    (warning,) = check_path_filter_case(ctx)
    assert warning.passed is False
    assert "`tests/**`" in warning.message
    assert "`Tests/OrchardTests/AppleTests.swift`" in warning.message


@pytest.mark.parametrize(
    ("paths", "matches", "case", "fails", "named"),
    (
        pytest.param(
            [OWN_WORKFLOW, "Package.swift", "Sources/**", "Tests/**"],
            [True],
            [True],
            False,
            (),
            id="live-source-entries",
        ),
        pytest.param(
            ["lib/**", "uv.lock"],
            [False],
            [True],
            True,
            ("lib/**", "uv.lock"),
            id="all-dead",
        ),
        pytest.param(
            [OWN_WORKFLOW, "Sources/**", "tests/**", "citation.cff"],
            [True],
            [False],
            False,
            ("tests/**",),
            id="case-hint",
        ),
        pytest.param([OWN_WORKFLOW], [True], [True], False, (), id="own-file-only"),
        pytest.param(
            ["**.swift", "recipes/**/*.md"], [True], [True], False, (), id="globstar"
        ),
        pytest.param(
            ["Sources/**", "!uv.lock"], [True], [True], False, (), id="negation"
        ),
        pytest.param(None, [None], [None], False, (), id="no-paths"),
    ),
)
def test_path_filter_checks(paths, matches, case, fails, named):
    """A filter that reaches no tracked file but its own fails the run.

    The case warning names an entry that misses a tracked path by its case
    alone, and leaves an absent file like `citation.cff` alone. A filter that
    names only its own workflow file passes: it means to start on that file.
    `**.swift` reaches below the root and `recipes/**/*.md` matches a file
    right in `recipes/`, as GitHub's `**` does. A `!` entry is never read.
    """
    ctx = _path_filter_context(paths)
    fatal = _roster_check("path-filter-matches")
    advisory = _roster_check("path-filter-case")
    fatal_results = fatal.results(ctx)
    advisory_results = advisory.results(ctx)
    assert [r.passed for r in fatal_results] == matches
    assert [r.passed for r in advisory_results] == case
    assert any(fatal.fails(r) for r in fatal_results) is fails
    assert not any(advisory.fails(r) for r in advisory_results)
    failures = " ".join(
        r.message for r in (*fatal_results, *advisory_results) if r.passed is False
    )
    assert tuple(e for e in paths or () if f"`{e}`" in failures) == named


@pytest.mark.parametrize(
    ("stem", "config", "keys"),
    (
        pytest.param("tests", Config(), True, id="synced"),
        pytest.param("orchard", Config(), False, id="repository-owned"),
        pytest.param(
            "tests",
            Config(workflow=WorkflowConfig(sync=False)),
            False,
            id="sync-off",
        ),
    ),
)
def test_path_filter_checks_point_at_the_fix(stem, config, keys):
    """A filter that `repomatic init` writes is corrected in `[tool.repomatic]`.

    An edit to the file itself is lost on the next sync. A workflow the sync
    does not write keeps its filter, so the fix is in the file.
    """
    ctx = _path_filter_context(["lib/**", "tests/**"], stem=stem, config=config)
    messages = [
        result.message
        for check in (check_path_filter_matches, check_path_filter_case)
        for result in check(ctx)
        if result.passed is False
    ]
    assert len(messages) == 2
    for message in messages:
        for key in ("workflow.paths", "workflow.ignore-paths", "workflow.extend-paths"):
            assert (f"{key}`" in message) is keys
        assert ("in the workflow file" in message) is not keys


def test_path_filter_checks_read_each_trigger():
    """Each trigger gets its verdict, and an entry warns once per workflow."""
    triggers = {
        "push": {"paths": ["Sources/**", "tests/**"]},
        "pull_request": {"paths": ["Sources/**", "tests/**"]},
        "pull_request_target": {"paths": ["tests/**"]},
        "workflow_dispatch": None,
    }
    text = yaml.safe_dump({"on": triggers, "jobs": {}}, sort_keys=False)
    ctx = _workflows(tests=text)
    ctx.__dict__["tracked_paths"] = ORCHARD_TRACKED
    assert [r.passed for r in check_path_filter_matches(ctx)] == [True, True, False]
    (warning,) = check_path_filter_case(ctx)
    assert warning.message.count("`tests/**`") == 1


def test_path_filter_checks_skip_outside_a_git_checkout(tmp_path, monkeypatch):
    """With no git index to read, neither check can tell what a filter reaches."""
    monkeypatch.chdir(tmp_path)
    ctx = _workflows(tests=yaml.safe_dump({"on": {"push": {"paths": ["uv.lock"]}}}))
    assert ctx.tracked_paths is None
    for check in (check_path_filter_matches, check_path_filter_case):
        (result,) = check(ctx)
        assert result.passed is None
        assert "no git checkout" in result.message


def test_path_filter_checks_settled_in_this_repository():
    """This repository's own filters pass both checks.

    `lint-repo` runs here on every push, and the fatal one would fail it.
    """
    ctx = LintContext()
    for check in (check_path_filter_matches, check_path_filter_case):
        assert [r.message for r in check(ctx) if r.passed is False] == []


def test_every_path_filter_here_names_its_own_workflow():
    """Each `paths:` filter of this repository matches its own workflow file.

    These filters are the canonical ones that `repomatic init` copies
    downstream, so an edit to a synced workflow always starts a run of it.
    `path-filter-matches` reads such a filter past that entry, and passes a
    filter that names nothing else.
    """
    filters = path_filters(load_workflows(PROJECT_ROOT / WORKFLOW_DIR))
    assert filters
    for path_filter in filters:
        own = (path_filter.workflow_path,)
        assert path_filter.dead_entries(own) != path_filter.entries, path_filter


@pytest.mark.parametrize(
    ("ref", "passed", "needle"),
    [
        pytest.param("v5.8.0", True, "version is pinned", id="version-tag"),
        pytest.param(
            "1234567890abcdef1234567890abcdef12345678",
            True,
            "version is pinned",
            id="commit-sha",
        ),
        pytest.param("main", False, "@main", id="floating-branch"),
    ],
)
def test_thin_caller_pins(ref, passed, needle):
    """A caller must pin the upstream workflow to a release, never to a branch."""
    (result,) = check_thin_caller_pins(_workflows(lint=_caller("lint.yaml", ref)))
    assert result.passed is passed
    assert needle in result.message


def test_thin_caller_checks_skip_without_a_thin_caller():
    """A repository calling no upstream workflow has no caller to check."""
    ctx = _workflows(ci='---\n"on":\n  push:\njobs:\n  build:\n    runs-on: x\n')
    for check in (
        check_thin_caller_pins,
        check_thin_caller_triggers,
        check_thin_caller_secrets,
    ):
        (result,) = check(ctx)
        assert result.passed is None
        assert "no thin caller" in result.message


def test_thin_caller_triggers_match():
    """Pass when triggers match canonical."""
    # lint.yaml has: workflow_dispatch, push, pull_request.
    body = _caller("lint.yaml").replace(
        "---\n", '---\n"on":\n  workflow_dispatch:\n  push:\n  pull_request:\n'
    )
    (result,) = check_thin_caller_triggers(_workflows(lint=body))
    assert result.passed is True


def test_thin_caller_triggers_match_an_event_list():
    """A caller can list its triggers on one line."""
    body = _caller("lint.yaml").replace(
        "---\n", "---\non: [workflow_dispatch, push, pull_request]\n"
    )
    (result,) = check_thin_caller_triggers(_workflows(lint=body))
    assert result.passed is True


def test_thin_caller_triggers_missing():
    """Fail when a trigger is missing."""
    body = _caller("lint.yaml").replace("---\n", '---\n"on":\n  push:\n')
    (result,) = check_thin_caller_triggers(_workflows(lint=body))
    assert result.passed is False
    assert "missing:" in result.message


def test_thin_caller_triggers_extra():
    """Fail when a caller declares a trigger absent from canonical."""
    canonical = yaml.safe_load(get_data_content("cancel-runs.yaml"))
    triggers = canonical.get(True, canonical.get("on"))
    triggers.pop("workflow_call")
    triggers["workflow_dispatch"] = None
    body = yaml.safe_dump({"on": triggers}) + _caller("cancel-runs.yaml").removeprefix(
        "---\n"
    )
    (result,) = check_thin_caller_triggers(_workflows(**{"cancel-runs": body}))
    assert result.passed is False
    assert "extra: workflow_dispatch" in result.message


def test_thin_caller_triggers_skip_a_workflow_this_release_lacks():
    """A caller of an upstream workflow this release does not ship is not judged."""
    (result,) = check_thin_caller_triggers(_workflows(papaya=_caller("papaya.yaml")))
    assert result.passed is None
    assert result.message == (
        "papaya.yaml: calls papaya.yaml, which this repomatic release does not bundle."
    )


def test_generated_release_caller_lints_clean():
    """The generated downstream `release.yaml` passes every workflow check.

    It synthesizes `push` and `workflow_dispatch` because `_release-engine.yaml`
    is call-only, and its build lane calls a workflow that declares no secrets.
    """
    ctx = _workflows(release=generate_thin_caller("release.yaml", version="v5.8.0"))
    for check in (
        check_workflow_dispatch,
        check_thin_caller_pins,
        check_thin_caller_triggers,
        check_thin_caller_secrets,
        check_workflow_permissions,
    ):
        assert [r.message for r in check(ctx) if r.passed is False] == []


def test_generated_cancel_runs_caller_is_exempt_from_the_dispatch_check():
    """`cancel-runs.yaml` lacks a manual trigger on purpose, and so may its caller."""
    ctx = _workflows(**{
        "cancel-runs": generate_thin_caller("cancel-runs.yaml", version="v5.8.0")
    })
    (dispatch,) = check_workflow_dispatch(ctx)
    assert dispatch.passed is None
    (triggers,) = check_thin_caller_triggers(ctx)
    assert triggers.passed is True


ALL_RELEASE_SECRETS = (
    "    secrets:\n"
    "      REPOMATIC_PAT: ${{ secrets.REPOMATIC_PAT }}\n"
    "      VIRUSTOTAL_API_KEY: ${{ secrets.VIRUSTOTAL_API_KEY }}\n"
)
"""Every secret `_release-engine.yaml` declares, passed explicitly."""


@pytest.mark.parametrize(
    ("workflow", "secrets_block", "passed", "needle"),
    [
        pytest.param(
            "_release-engine.yaml",
            ALL_RELEASE_SECRETS,
            True,
            "all secrets passed",
            id="all-passed-explicitly",
        ),
        # `secrets: inherit` predates the explicit form and still satisfies it.
        pytest.param(
            "_release-engine.yaml",
            "    secrets: inherit\n",
            True,
            "inherit",
            id="inherit",
        ),
        pytest.param(
            "_release-engine.yaml",
            "",
            False,
            "no secrets passed",
            id="none-passed",
        ),
        pytest.param(
            "_release-engine.yaml",
            "    secrets:\n"
            "      VIRUSTOTAL_API_KEY: ${{ secrets.VIRUSTOTAL_API_KEY }}\n",
            False,
            "REPOMATIC_PAT",
            id="partially-passed",
        ),
        pytest.param(
            "lint.yaml",
            "    secrets:\n"
            "      CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN }}\n"
            "      CLOUDFLARE_R2_ACCESS_KEY_ID:"
            " ${{ secrets.CLOUDFLARE_R2_ACCESS_KEY_ID }}\n"
            "      CLOUDFLARE_R2_SECRET_ACCESS_KEY:"
            " ${{ secrets.CLOUDFLARE_R2_SECRET_ACCESS_KEY }}\n"
            "      REPOMATIC_NOTIFICATIONS_PAT:"
            " ${{ secrets.REPOMATIC_NOTIFICATIONS_PAT }}\n"
            "      REPOMATIC_PAT: ${{ secrets.REPOMATIC_PAT }}\n"
            "      VIRUSTOTAL_API_KEY: ${{ secrets.VIRUSTOTAL_API_KEY }}\n",
            True,
            "all secrets passed",
            id="lint-all-passed",
        ),
        pytest.param(
            "autolock.yaml", "", True, "no secrets required", id="none-declared"
        ),
        # A workflow this release does not ship has no declaration to read.
        pytest.param("papaya.yaml", "", None, "does not bundle", id="not-bundled"),
    ],
)
def test_thin_caller_secrets(workflow, secrets_block, passed, needle):
    """A caller must forward every secret its canonical workflow declares."""
    ctx = _workflows(caller=_caller(workflow, extra=secrets_block))
    (result,) = check_thin_caller_secrets(ctx)
    assert result.passed is passed
    assert needle in result.message


def test_thin_caller_secrets_read_the_job_calling_the_canonical_workflow():
    """Another job's `secrets:` never stands in for the canonical lane's.

    The build lane comes first in the downstream `release.yaml`. Read in
    document order, its partial mapping would be held against the engine's
    secrets, and the engine lane's own complete mapping never read.
    """
    body = (
        "---\njobs:\n"
        "  build:\n"
        f"    uses: {DEFAULT_REPO}/.github/workflows/_release-build.yaml@v5.8.0\n"
        "    secrets:\n"
        "      VIRUSTOTAL_API_KEY: ${{ secrets.VIRUSTOTAL_API_KEY }}\n"
        "  release:\n"
        f"    uses: {DEFAULT_REPO}/.github/workflows/_release-engine.yaml@v5.8.0\n"
        f"{ALL_RELEASE_SECRETS}"
    )
    (result,) = check_thin_caller_secrets(_workflows(release=body))
    assert result.passed is True
    assert result.message.startswith("release.yaml:release:")


# A SHA-pinned thin-caller `uses:` ref to the upstream toolkit, declaring v6.29.0.
_UPSTREAM_REF = (
    "jobs:\n"
    "  lint:\n"
    "    uses: kdeldycke/repomatic/.github/workflows/lint.yaml"
    "@1234567890abcdef1234567890abcdef12345678 # v6.29.0\n"
)


def test_inline_pins_match_upstream_flags_lagging_pin():
    """An inline pin behind the uses: ref version is a fatal error."""
    ctx = _workflows(
        lint=_UPSTREAM_REF,
        tests="      - run: uvx --no-progress 'repomatic==6.28.1' metadata\n",
    )
    result = check_inline_pins_match_upstream(ctx)
    assert result.passed is False
    assert "6.28.1" in result.message
    assert "6.29.0" in result.message
    assert "tests.yaml" in result.message


def test_inline_pins_match_upstream_accepts_synced_pin():
    """An inline pin equal to the uses: ref version passes."""
    ctx = _workflows(
        lint=_UPSTREAM_REF,
        tests="      - run: uvx --no-progress 'repomatic==6.29.0' metadata\n",
    )
    result = check_inline_pins_match_upstream(ctx)
    assert result.passed is True
    assert "match" in result.message


def test_inline_pins_match_upstream_skips_without_refs():
    """The canonical repo (local `uv run`, no upstream refs) has nothing to check."""
    ctx = _workflows(
        tests="      - run: uv --no-progress run --frozen -- repomatic metadata\n"
    )
    result = check_inline_pins_match_upstream(ctx)
    assert result.passed is None
    assert "nothing to compare" in result.message


# ---------------------------------------------------------------------------
# Self-pin cooldown exemption check tests
# ---------------------------------------------------------------------------

_COOLDOWN_ENV = 'env:\n  UV_EXCLUDE_NEWER: "1 week"\n'
"""The workflow-level cooldown that makes an unexempt inline pin unresolvable."""


def test_self_pin_exemption_flags_unexempt_pin():
    """A pin resolving under a cooldown without the bypass is a fatal error."""
    ctx = _workflows(
        tests=_COOLDOWN_ENV
        + "      - run: uvx --no-progress 'repomatic==7.11.0' metadata\n"
    )
    result = check_self_pin_cooldown_exemption(ctx)
    assert result.passed is False
    assert "tests.yaml" in result.message
    assert cooldown_exemption("repomatic") in result.message


def test_self_pin_exemption_accepts_exempt_pin():
    """The spelling both writers emit passes."""
    ctx = _workflows(
        tests=_COOLDOWN_ENV
        + f"      - run: uvx --no-progress {cooldown_exemption('repomatic')}"
        " 'repomatic==7.11.0' metadata\n"
    )
    result = check_self_pin_cooldown_exemption(ctx)
    assert result.passed is True


def test_self_pin_exemption_ignores_workflow_without_cooldown():
    """No cooldown means nothing to exempt, so a bare pin resolves fine."""
    ctx = _workflows(
        tests="      - run: uvx --no-progress 'repomatic==7.11.0' metadata\n"
    )
    result = check_self_pin_cooldown_exemption(ctx)
    assert result.passed is None
    assert "no inline pin" in result.message


# ---------------------------------------------------------------------------
# setup-uv version pin check tests
# ---------------------------------------------------------------------------


def _setup_uv_step(version: str | None) -> str:
    """Render a `setup-uv` step, optionally pinning the uv it installs."""
    step = "      - uses: astral-sh/setup-uv@c771a70e # v9.0.0\n"
    if version:
        step += f'        with:\n          version: "{version}"\n'
    return step


def _setup_uv_workflow(*versions: str | None) -> str:
    """A one-job workflow whose steps pin *versions*, `None` for unpinned."""
    steps = "".join(_setup_uv_step(version) for version in versions)
    return f"on: push\njobs:\n  build:\n    steps:\n{steps}"


def test_setup_uv_version_pin_flags_unpinned_step():
    """A step with no `version:` input installs whatever uv is newest."""
    result = check_setup_uv_version_pin(_workflows(tests=_setup_uv_workflow(None)))
    assert result.passed is False
    assert "tests.yaml" in result.message


def test_setup_uv_version_pin_accepts_pinned_steps():
    """Every step naming the same version passes."""
    result = check_setup_uv_version_pin(
        _workflows(tests=_setup_uv_workflow("0.12.1", "0.12.1"))
    )
    assert result.passed is True
    assert "0.12.1" in result.message


def test_setup_uv_version_pin_flags_unpinned_step_next_to_pinned_one():
    """A pinned step does not vouch for an unpinned one beside it."""
    result = check_setup_uv_version_pin(
        _workflows(tests=_setup_uv_workflow(None, "0.12.1"))
    )
    assert result.passed is False


def test_setup_uv_version_pin_flags_split_versions():
    """Steps pinning two versions silently test two uv releases."""
    result = check_setup_uv_version_pin(
        _workflows(
            tests=_setup_uv_workflow("0.12.1"), lint=_setup_uv_workflow("0.12.2")
        )
    )
    assert result.passed is False
    assert "0.12.1" in result.message
    assert "0.12.2" in result.message


# ---------------------------------------------------------------------------
# Metadata key check tests
# ---------------------------------------------------------------------------


def _metadata_step(command):
    """A one-job workflow whose single step runs *command*."""
    return f"on: push\njobs:\n  metadata:\n    steps:\n      - run: {command}\n"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        # Upstream spelling: the CLI comes from the project's own lockfile.
        pytest.param(
            "uv --no-progress run --frozen -- repomatic show-metadata"
            " --output-format github-json"
            ' --output "$GITHUB_OUTPUT" cli_scripts package_name',
            ["cli_scripts", "package_name"],
            id="uv-run",
        ),
        # Downstream spelling: the CLI comes from a pinned uvx environment.
        pytest.param(
            "uvx --no-progress 'repomatic==8.6.0' show-metadata"
            " --output-format github-json"
            ' --output "$GITHUB_OUTPUT" cli_scripts package_name',
            ["cli_scripts", "package_name"],
            id="uvx-pinned",
        ),
        # An option's value is never a key, whether attached or separate.
        pytest.param(
            "repomatic show-metadata --output-format=json current_version",
            ["current_version"],
            id="inline-option-value",
        ),
        pytest.param(
            "repomatic show-metadata --output-format json current_version",
            ["current_version"],
            id="separate-option-value",
        ),
        pytest.param(
            "repomatic show-metadata -o out current_version",
            ["current_version"],
            id="short-option-value",
        ),
        # Words belonging to another command are not arguments to this one.
        pytest.param(
            "repomatic show-metadata current_version && echo done",
            ["current_version"],
            id="shell-operator",
        ),
        pytest.param(
            "repomatic show-metadata current_version\necho done",
            ["current_version"],
            id="second-line",
        ),
        pytest.param("uv run pytest -m once", [], id="unrelated-command"),
        # `show-metadata` also names a step id, an output and a job. Only the
        # token following the package invocation is the subcommand.
        pytest.param("echo show-metadata cli_scripts", [], id="bare-word"),
        pytest.param("grep show-metadata harvest.txt", [], id="bare-word-with-path"),
        # No positional key: the command dumps every one of them.
        pytest.param("uvx 'repomatic==7.11.0' show-metadata", [], id="no-keys"),
        pytest.param(
            "uvx repomatic show-metadata --output out.json", [], id="only-options"
        ),
        # An unbalanced quote is a line a shell rejects too: no guess beats a
        # wrong one.
        pytest.param(
            "uvx repomatic show-metadata 'test_matrix", [], id="unbalanced-quote"
        ),
    ],
)
def test_requested_metadata_keys(command, expected):
    """Positional keys are read off the command line the way Click reads them."""
    assert requested_metadata_keys(command, "repomatic") == expected


def test_metadata_keys_flags_a_retired_key():
    """A key removed upstream fails the lint instead of the next workflow run."""
    ctx = _workflows(
        ci=_metadata_step(
            "uvx --no-progress 'repomatic==7.11.0' show-metadata cli_scripts"
            " coverage_cells"
        )
    )
    failures = [r for r in check_metadata_keys(ctx) if r.passed is False]
    assert failures
    assert "coverage_cells" in failures[0].message
    assert "show-metadata --list-keys" in failures[0].message


def test_metadata_keys_accepts_current_keys():
    """Keys the command still answers raise nothing."""
    ctx = _workflows(
        ci=_metadata_step("repomatic show-metadata cli_scripts package_name")
    )
    assert all(r.passed is not False for r in check_metadata_keys(ctx))


def test_metadata_keys_skips_a_repo_that_never_calls_it():
    """No invocation to read is a skip, not a pass."""
    ctx = _workflows(ci=_metadata_step("echo apricot"))
    assert [r.passed for r in check_metadata_keys(ctx)] == [None]


def test_metadata_value_options_match_the_command():
    """The hand-listed value options cover every one the command declares.

    `check_metadata_keys` cannot import the CLI to ask (see
    `METADATA_VALUE_OPTIONS`), so the list is pinned here instead: an option
    gaining a value would otherwise make the lint read that value as a key.
    """
    declared = {
        opt
        for param in show_metadata.params
        if not getattr(param, "is_flag", False)
        for opt in (*param.opts, *param.secondary_opts)
        if opt.startswith("-")
    }
    assert declared == set(METADATA_VALUE_OPTIONS)


def test_metadata_keys_covers_every_workflow_of_this_repo():
    """This repository's own workflows only ask for keys that exist."""
    results = check_metadata_keys(LintContext())
    assert results
    assert all(r.passed is not False for r in results)


# ---------------------------------------------------------------------------
# Release path check tests
# ---------------------------------------------------------------------------


def test_release_path_without_the_reusable_workflows():
    """A repository holding no release workflow gets one line per gate, and no more.

    That is every downstream repository: its thin caller holds no gated step.
    """
    results = check_release_path(_workflows(lint=_caller("lint.yaml")))
    assert len(results) == len(RELEASE_ONLY_GATES)
    assert all(r.passed is True for r in results)
    assert all(r.message.startswith("Release path: ") for r in results)


@pytest.mark.parametrize(
    ("condition", "needle"),
    [
        pytest.param("", "no step or job of that name carries an `if:`", id="none"),
        pytest.param(
            "        if: fromJSON(needs.metadata.outputs.release_assets)\n",
            "its `if:` never tests `manpages_script`",
            id="wrong-key",
        ),
    ],
)
def test_release_path_reads_the_condition_of_each_gated_step(condition, needle):
    """A release-only step whose `if:` misses its metadata key fails the check."""
    engine = (
        "---\njobs:\n  release:\n    steps:\n"
        f"      - name: 📖 Man pages\n{condition}"
        "      - name: 📎 Extra release assets\n"
        "        if: fromJSON(needs.metadata.outputs.release_assets)\n"
    )
    results = check_release_path(_workflows(**{"_release-engine": engine}))
    # One line per gate, then one per keyed gate of the engine. The build
    # workflow is absent, so its gate has no step to read.
    gated = results[len(RELEASE_ONLY_GATES) :]
    assert [r.passed for r in gated] == [False, True]
    assert gated[0].message.startswith("`📖 Man pages` ")
    assert needle in gated[0].message
    assert gated[1].message == "`📎 Extra release assets` gates on `release_assets`."


def test_release_path_skips_a_project_that_builds_no_package(tmp_path, monkeypatch):
    """A uv virtual project never releases, so no release step is reported."""
    metadata_from_pyproject(
        tmp_path,
        monkeypatch,
        '[project]\nname = "basket"\nversion = "1.0.0"\n\n[tool.uv]\npackage = false\n',
    )
    results = check_release_path(_workflows())
    assert [result.passed for result in results] == [None]
    assert "`[tool.uv] package = false`" in results[0].message


def test_release_path_flags_a_gate_on_a_retired_metadata_key():
    """A gate naming a key the metadata no longer carries never opens."""
    gate = ReleaseGate("🍈 Melon", "_release-engine.yaml", "papaya_key", "a papaya")
    with patch("repomatic.lint_repo.workflows.RELEASE_ONLY_GATES", (gate,)):
        (result,) = check_release_path(_workflows())
    assert result.passed is False
    assert "`papaya_key`, which no longer exists" in result.message


# ---------------------------------------------------------------------------
# Ruleset and branch protection check tests
# ---------------------------------------------------------------------------


def _rulesets_context(rulesets: list[dict] | None) -> LintContext:
    """A context whose rulesets API answered *rulesets*."""
    ctx = LintContext(repo="owner/repo")
    ctx.__dict__["rulesets"] = rulesets
    return ctx


def test_check_branch_ruleset_found():
    """Active branch ruleset is detected."""
    ctx = _rulesets_context([
        {"name": "main", "target": "branch", "enforcement": "active"},
    ])
    passed, msg = check_branch_ruleset_on_default(ctx)
    assert passed is True
    assert "main" in msg


@pytest.mark.parametrize(
    "rulesets",
    (
        pytest.param(
            [{"name": "tags", "target": "tag", "enforcement": "active"}],
            id="tag-ruleset-only",
        ),
        pytest.param(
            [{"name": "main", "target": "branch", "enforcement": "disabled"}],
            id="disabled-branch-ruleset",
        ),
    ),
)
def test_check_branch_ruleset_none(rulesets):
    """No active branch ruleset returns failure."""
    passed, _msg = check_branch_ruleset_on_default(_rulesets_context(rulesets))
    assert passed is False


def test_check_branch_ruleset_api_error():
    """An unreadable rulesets API is indeterminate, not a failure.

    Matches `check_tag_protection_rules`, which reads the same payload. The
    setup guide still treats the `None` as incomplete and keeps the step open.
    """
    passed, msg = check_branch_ruleset_on_default(_rulesets_context(None))
    assert passed is None
    assert "skipped" in msg


@pytest.mark.parametrize(
    ("rulesets", "passed"),
    (
        pytest.param(
            [{"name": "release-tags", "target": "tag", "enforcement": "active"}],
            False,
            id="active-tag-ruleset",
        ),
        pytest.param(
            [{"name": "release-tags", "target": "tag", "enforcement": "evaluate"}],
            True,
            id="evaluate-mode",
        ),
        pytest.param(None, None, id="unreadable"),
    ),
)
def test_check_tag_protection_rules(rulesets, passed):
    """Only an active ruleset aimed at tags can block the release tag push."""
    result = check_tag_protection_rules(_rulesets_context(rulesets))
    assert result.passed is passed


def test_ruleset_checks_on_a_plan_without_rulesets():
    """Warn that the branch is open, and skip what the plan cannot hold.

    The plan gives the private repository neither rulesets nor branch
    protection rules, so no tag ruleset can block a release, and the GraphQL
    list of rules is not read.
    """
    ctx = _rulesets_context(None)
    ctx.__dict__["rulesets_need_upgrade"] = True
    passed, msg = check_branch_ruleset_on_default(ctx)
    assert passed is False
    assert "deletion and force pushes" in msg
    assert check_tag_protection_rules(ctx).passed is True
    with patch("repomatic.lint_repo.settings.gh_graphql") as graphql:
        passed, msg = check_classic_branch_protection(ctx)
    graphql.assert_not_called()
    assert passed is None
    assert "skipped" in msg


def _graphql_rules(*patterns: str) -> dict:
    """Wrap branch patterns in the envelope `gh_graphql` hands back."""
    return {
        "repository": {
            "branchProtectionRules": {
                "nodes": [{"pattern": pattern} for pattern in patterns]
            }
        }
    }


def test_check_classic_branch_protection_none():
    """A repository holding only rulesets passes."""
    with patch(
        "repomatic.lint_repo.settings.gh_graphql", return_value=_graphql_rules()
    ):
        passed, msg = check_classic_branch_protection(SETTINGS_CONTEXT)
    assert passed is True
    assert "rulesets" in msg


@pytest.mark.parametrize(
    ("patterns", "expected"),
    (
        (("main",), ("`main`",)),
        # Sorted, so the message is stable whatever order the API answers in.
        (("release/*", "main"), ("`main`", "`release/*`")),
    ),
)
def test_check_classic_branch_protection_found(patterns, expected):
    """Every surviving rule is named, and both settings pages are linked."""
    with patch(
        "repomatic.lint_repo.settings.gh_graphql",
        return_value=_graphql_rules(*patterns),
    ):
        passed, msg = check_classic_branch_protection(SETTINGS_CONTEXT)
    assert passed is False
    positions = [msg.find(pattern) for pattern in expected]
    assert all(position >= 0 for position in positions)
    assert positions == sorted(positions)
    assert "https://github.com/owner/repo/settings/rules" in msg
    assert "https://github.com/owner/repo/settings/branches" in msg


def test_check_classic_branch_protection_api_error():
    """Reading the rules needs admin, so a refusal skips instead of passing.

    A token without admin gets the same `RuntimeError` as a network failure.
    Answering `True` there would report a clean repository on the strength of
    a question nobody managed to ask.
    """
    with patch(
        "repomatic.lint_repo.settings.gh_graphql", side_effect=GhCommandError("403")
    ):
        passed, msg = check_classic_branch_protection(SETTINGS_CONTEXT)
    assert passed is None
    assert "skipped" in msg


@pytest.mark.parametrize(
    "payload",
    (
        None,
        {},
        {"repository": None},
        {"repository": {"branchProtectionRules": None}},
        {"repository": {"branchProtectionRules": {"nodes": None}}},
    ),
)
def test_check_classic_branch_protection_partial_payload(payload):
    """A partial GraphQL response reads as no rules, never as a crash.

    GraphQL answers `200` with a null branch when a field resolves to nothing,
    so every level of the envelope can arrive empty.
    """
    with patch("repomatic.lint_repo.settings.gh_graphql", return_value=payload):
        passed, _msg = check_classic_branch_protection(SETTINGS_CONTEXT)
    assert passed is True


@pytest.mark.parametrize(
    ("response", "passed", "fragment"),
    (
        pytest.param(
            {"enabled": True, "enforced_by_owner": False}, True, "enabled", id="on"
        ),
        pytest.param(
            {"enabled": False, "enforced_by_owner": False},
            False,
            "not enabled",
            id="off",
        ),
        # An API failure is indeterminate, not a failure.
        pytest.param(None, None, "skipped", id="unreadable"),
    ),
)
def test_check_immutable_releases(response, passed, fragment):
    """The immutable releases setting reads as on, off or unknown."""
    with patch("repomatic.lint_repo.settings.gh_json", return_value=response):
        result = check_immutable_releases(SETTINGS_CONTEXT)
    assert result.passed is passed
    assert fragment in result.message


@pytest.mark.parametrize(
    ("response", "passed", "fragment"),
    (
        pytest.param(
            {"approval_policy": "first_time_contributors"},
            True,
            "Fork PR approval policy: first_time_contributors.",
            id="strict",
        ),
        pytest.param(
            {"approval_policy": "first_time_contributors_new_to_github"},
            False,
            "https://github.com/owner/repo/settings/actions",
            id="lax",
        ),
        # A policy GitHub adds later is neither, so the check cannot judge it.
        pytest.param(
            {"approval_policy": "papaya"},
            None,
            "skipped (unknown policy 'papaya')",
            id="unknown",
        ),
    ),
)
def test_check_fork_pr_approval_policy(response, passed, fragment):
    """The approval policy passes, fails or skips by the set its value is in."""
    with patch("repomatic.lint_repo.settings.gh_json", return_value=response):
        result = check_fork_pr_approval_policy(SETTINGS_CONTEXT)
    assert result.passed is passed
    assert fragment in result.message


def _security_settings(scanning: str, push: str) -> dict[str, object]:
    """A repository object carrying the two secret scanning settings."""
    return {
        "security_and_analysis": {
            "secret_scanning": {"status": scanning},
            "secret_scanning_push_protection": {"status": push},
        }
    }


@pytest.mark.parametrize(
    ("repo_object", "passed", "fragment"),
    (
        pytest.param(
            _security_settings("enabled", "enabled"),
            True,
            "are on",
            id="both-on",
        ),
        pytest.param(
            _security_settings("enabled", "disabled"),
            False,
            "repository: Push protection. Turn on under"
            " https://github.com/owner/repo/settings/security_analysis",
            id="push-protection-off",
        ),
        pytest.param(
            _security_settings("disabled", "disabled"),
            False,
            "repository: Secret Protection and Push protection.",
            id="both-off",
        ),
        # GitHub leaves the block out for a caller without admin permissions.
        pytest.param({"private": False}, None, "skipped", id="block-absent"),
        pytest.param(None, None, "skipped", id="unreadable-repository"),
    ),
)
def test_check_secret_scanning(repo_object, passed, fragment):
    """Only a setting read as disabled fails; one not read at all skips."""
    ctx = _offline(repo="owner/repo", repo_object=repo_object)
    result = check_secret_scanning(ctx)
    assert result.passed is passed
    assert fragment in result.message


@pytest.mark.parametrize(
    ("repo_object", "passed", "fragment"),
    (
        pytest.param(
            {"pull_request_creation_policy": "collaborators_only"},
            True,
            "Only collaborators",
            id="collaborators-only",
        ),
        pytest.param(
            {"pull_request_creation_policy": "all"},
            False,
            "Restrict it to collaborators under https://github.com/owner/repo/settings",
            id="anyone",
        ),
        pytest.param({"private": False}, None, "skipped", id="policy-absent"),
        pytest.param(None, None, "skipped", id="unreadable-repository"),
    ),
)
def test_check_pull_request_creation_policy(repo_object, passed, fragment):
    """Only a policy open to anyone fails; one not read at all skips."""
    ctx = _offline(repo="owner/repo", repo_object=repo_object)
    result = check_pull_request_creation_policy(ctx)
    assert result.passed is passed
    assert fragment in result.message


@pytest.mark.parametrize(
    ("repo_name", "private", "applies"),
    (
        pytest.param("awesome-fruits", False, True, id="public-awesome-list"),
        pytest.param("awesome-fruits", True, False, id="private-awesome-list"),
        pytest.param("orchard", False, False, id="public-code-project"),
    ),
)
def test_pull_request_creation_policy_applies_to_a_public_awesome_list_only(
    repo_name, private, applies
):
    """An awesome list takes outside link suggestions through an issue form.

    A code project wants outside pull requests, and a private repository takes
    none.
    """
    ctx = _offline(
        repo=f"owner/{repo_name}",
        repo_name=repo_name,
        repo_object={"private": private},
    )
    assert _roster_check("pull-request-creation-policy").applies(ctx) is applies


def _features(**fields: object) -> dict[str, object]:
    """A repository object holding every recommended feature state, then *fields*."""
    return {toggle.field: toggle.wanted for toggle in REPOSITORY_FEATURES} | fields


def test_check_repository_features_passes_on_the_recommended_states():
    """Each setting in its recommended state passes on a line of its own."""
    ctx = _offline(repo="owner/repo", repo_object=_features())
    assert list(check_repository_features(ctx)) == [
        CheckResult(True, "Wikis: off."),
        CheckResult(True, "Projects: off."),
        CheckResult(True, "Discussions: off."),
        CheckResult(True, "Automatically delete head branches: on."),
    ]


@pytest.mark.parametrize(
    ("field", "value", "message"),
    (
        pytest.param(
            "has_wiki",
            True,
            "Wikis: on. Turn it off under https://github.com/owner/repo/settings",
            id="wikis-on",
        ),
        pytest.param(
            "has_projects",
            True,
            "Projects: on. Turn it off under https://github.com/owner/repo/settings",
            id="projects-on",
        ),
        pytest.param(
            "has_discussions",
            True,
            "Discussions: on. Turn it off under https://github.com/owner/repo/settings",
            id="discussions-on",
        ),
        pytest.param(
            "delete_branch_on_merge",
            False,
            "Automatically delete head branches: off. Turn it on under"
            " https://github.com/owner/repo/settings",
            id="head-branches-kept",
        ),
    ),
)
def test_check_repository_features_names_the_setting_to_change(field, value, message):
    """A setting in the other state fails alone, and names its fix and its page."""
    ctx = _offline(repo="owner/repo", repo_object=_features(**{field: value}))
    results = list(check_repository_features(ctx))
    assert [result for result in results if result.passed is not True] == [
        CheckResult(False, message)
    ]


@pytest.mark.parametrize("toggle", REPOSITORY_FEATURES, ids=lambda toggle: toggle.field)
def test_check_repository_features_skips_a_setting_it_cannot_read(toggle):
    """A field the repository object leaves out skips its own line only.

    GitHub returns `delete_branch_on_merge` only to a token with
    `Contents: Read and write`, so a `lint-repo` run without `REPOMATIC_PAT`
    meets this case. The three settings it can still read keep reporting.
    """
    repo_object = _features()
    del repo_object[toggle.field]
    ctx = _offline(repo="owner/repo", repo_object=repo_object)
    verdicts = [result.passed for result in check_repository_features(ctx)]
    assert verdicts == [None if row is toggle else True for row in REPOSITORY_FEATURES]


def test_check_repository_features_skips_an_unreadable_repository():
    """No repository object means no setting read, and no failure either."""
    ctx = _offline(repo="owner/repo", repo_object=None)
    results = list(check_repository_features(ctx))
    assert len(results) == len(REPOSITORY_FEATURES)
    assert all(result.passed is None for result in results)
    assert all("skipped" in result.message for result in results)


@pytest.mark.parametrize("private", (False, True), ids=("public", "private"))
def test_repository_features_warn_without_failing_the_run(private):
    """Every setting in the other state warns, and the run stays green.

    A project may keep its wiki or its discussions on purpose, so the check is
    a recommendation. GitHub offers the four settings on a private repository
    too, which the check therefore does not leave out.
    """
    flipped = {toggle.field: not toggle.wanted for toggle in REPOSITORY_FEATURES}
    ctx = _offline(repo="owner/repo", repo_object={"private": private, **flipped})
    found = _findings(ctx).get("repository-features", [])
    assert [result.passed for result in found] == [False] * len(REPOSITORY_FEATURES)
    assert not any(_roster_check("repository-features").fails(r) for r in found)


# ---------------------------------------------------------------------------
# Roster conformance tests
# ---------------------------------------------------------------------------


def _package_checks() -> dict[str, Callable]:
    """Every `check_*` function the `repomatic.lint_repo` modules define."""
    checks = {}
    for module_info in pkgutil.iter_modules(lint_repo.__path__):
        module = importlib.import_module(f"{lint_repo.__name__}.{module_info.name}")
        for name, value in vars(module).items():
            if (
                name.startswith("check_")
                and callable(value)
                and getattr(value, "__module__", "") == module.__name__
            ):
                checks[f"{module_info.name}.{name}"] = value
    return checks


def test_every_check_is_reachable_from_the_roster():
    """Every `check_*` the package defines is a check `lint-repo` runs.

    A check nobody calls is a check nobody benefits from: adding one means
    adding it to the roster, or the omission fails here.
    """
    run = {check.run for check in REPO_CHECKS}
    unreachable = sorted(
        name for name, func in _package_checks().items() if func not in run
    )
    assert not unreachable, (
        f"checks defined but never run by lint-repo: {unreachable}."
        " Add them to REPO_CHECKS."
    )


def test_repo_check_names_are_unique():
    """Two checks sharing a name would make the roster ambiguous to read."""
    names = [check.name for check in REPO_CHECKS]
    assert len(set(names)) == len(names), "duplicate RepoCheck names"


def test_help_lists_every_check():
    """`lint-repo --help` names every check the command runs, with its severity.

    The list renders from `REPO_CHECKS`, so this guards the wiring: a placeholder
    left unfilled, or a check the rendering drops, fails here.
    """
    result = CliRunner().invoke(repomatic, ["lint-repo", "--help"])
    assert result.exit_code == 0, result.output
    text = " ".join(result.output.split())
    assert "{checks}" not in text
    missing = [
        check.name
        for check in REPO_CHECKS
        if f"{check.summary} ({'error' if check.fatal else 'warning'})." not in text
    ]
    assert not missing, f"Checks absent from `lint-repo --help`: {missing}"


@pytest.mark.parametrize("check", REPO_CHECKS, ids=lambda check: check.name)
def test_check_description_opens_on_its_severity(check):
    """A check's docs bullet says whether it fails the job or only warns.

    A fatal check's description opens on `Fails`, any other on `Warns`, or on
    `Reports` for one that reports before it warns. The docs page renders these
    bullets under the `lint-repo` job, so a wrong verb misstates the severity.
    """
    verb = check.description.split(" ", 1)[0]
    if check.fatal:
        assert verb == "Fails", f"{check.name} is fatal: open on 'Fails'."
    else:
        assert verb in {"Warns", "Reports"}, f"{check.name} is not fatal: {verb!r}."
    assert not check.description.endswith("."), (
        f"{check.name}: job bullets on the page carry no closing period."
    )


def test_workflows_page_renders_every_check():
    """The `lint-repo` job docs render the roster rather than a hand-kept list."""
    page = (PROJECT_ROOT / "docs" / "workflows.md").read_text(encoding="UTF-8")
    job = page.partition("### 🏠 Lint repository metadata (`lint-repo`)")[2]
    job = job.partition("\n### ")[0]
    assert "print(repo_check_reference())" in job
    rendered = repo_check_reference().splitlines()
    assert rendered == [f"- {check.description}" for check in REPO_CHECKS]


@pytest.mark.parametrize(
    ("passed", "fatal", "fails"),
    (
        (False, True, True),
        (False, False, False),
        (None, True, False),
        (True, True, False),
    ),
)
def test_only_a_fatal_failure_fails_the_run(passed, fatal, fails):
    """A skip or an advisory failure leaves the run green."""
    check = RepoCheck("fig", lambda ctx: (), summary="", description="", fatal=fatal)
    assert check.fails(CheckResult(passed, "fig")) is fails


# ---------------------------------------------------------------------------
# setup-uv checksum coverage check tests
# ---------------------------------------------------------------------------


def _coverage(verified, *versions):
    """Run the coverage check over a workflow pinning *versions*."""
    ctx = _workflows(tests=_setup_uv_workflow(*versions))
    with patch(
        "repomatic.lint_repo.pins.setup_uv_verified_versions", return_value=verified
    ):
        return check_setup_uv_checksum_coverage(ctx)


def test_setup_uv_checksum_coverage_accepts_a_covered_pin():
    """A pinned uv the pinned action can hash is the state worth having."""
    result = _coverage(frozenset({"0.12.3"}), "0.12.3")
    assert result.passed is True
    assert "0.12.3" in result.message


def test_setup_uv_checksum_coverage_flags_an_uncovered_pin():
    """Two good pins can still verify nothing between them.

    `setup-uv` skips validation for a version absent from the table its own
    release bundles, on a debug line no CI log shows, so nothing else reports
    this.
    """
    result = _coverage(frozenset({"0.11.30"}), "0.12.3")
    assert result.passed is False
    assert "0.12.3" in result.message


def test_setup_uv_checksum_coverage_skips_on_an_unreadable_table():
    """An unreachable API is indeterminate, never a red run."""
    result = _coverage(None, "0.12.3")
    assert result.passed is None
    assert "unreadable" in result.message


def test_setup_uv_checksum_coverage_skips_without_a_pinned_version():
    """An unpinned step is the other check's finding, not this one's."""
    result = _coverage(frozenset({"0.12.3"}), None)
    assert result.passed is None
    assert "no pinned uv version" in result.message


def test_setup_uv_checksum_coverage_skips_without_workflows():
    """A repository with no workflow has nothing to check."""
    assert check_setup_uv_checksum_coverage(_workflows()).passed is None


def _required_version(required, *versions):
    """Run the required-version check over a workflow pinning *versions*.

    *required* is the `[tool.uv] required-version` of the context. The check
    also reads a `uv.toml` in the current directory, which the caller moves to
    a folder of its own.
    """
    tool_table = {} if required is None else {"uv": {"required-version": required}}
    ctx = LintContext(tool_table=tool_table)
    ctx.__dict__["workflow_texts"] = {
        Path(".github/workflows/tests.yaml"): _setup_uv_workflow(*versions)
    }
    return check_setup_uv_required_version(ctx)


@pytest.mark.parametrize(
    ("required", "versions", "passed"),
    [
        pytest.param(">=0.12.22", ("0.13.9",), True, id="above-the-floor"),
        pytest.param(">=0.12.22", ("0.12.22",), True, id="on-the-floor"),
        pytest.param(">=0.12.22", ("0.12.17",), False, id="below-the-floor"),
        pytest.param(">=0.12.22", ("0.13.9", "0.12.17"), False, id="one-step-below"),
        pytest.param("0.13.9", ("0.13.9",), True, id="bare-version-matches"),
        pytest.param("0.13.9", ("0.13.10",), False, id="bare-version-is-exact"),
        pytest.param(">=0.12.22", ("0.12.x",), None, id="range-input-left-out"),
        pytest.param(">=0.12.22", (None,), None, id="no-pinned-version"),
        pytest.param(None, ("0.12.17",), None, id="no-required-version"),
        pytest.param("one week", ("0.13.9",), None, id="unreadable-range"),
    ],
)
def test_setup_uv_required_version(required, versions, passed, tmp_path, monkeypatch):
    """Only a single pinned release checked against a readable range decides."""
    monkeypatch.chdir(tmp_path)
    assert _required_version(required, *versions).passed is passed


def test_setup_uv_required_version_names_the_pin_to_move(tmp_path, monkeypatch):
    """The red run says which uv pin falls outside the range, and where."""
    monkeypatch.chdir(tmp_path)
    result = _required_version(">=0.12.22", "0.13.9", "0.12.17")
    assert "0.12.17 in tests.yaml" in result.message
    assert "0.13.9" not in result.message
    assert "[tool.uv] required-version >=0.12.22" in result.message


@pytest.mark.parametrize(
    ("uv_toml", "tool_uv", "passed", "fragment"),
    (
        pytest.param(
            'required-version = ">=0.13.0"\n',
            ">=0.12.22",
            False,
            "uv.toml required-version >=0.13.0",
            id="uv-toml-refuses",
        ),
        pytest.param(
            'required-version = ">=0.12.22"\n',
            ">=0.13.0",
            True,
            "uv.toml required-version >=0.12.22",
            id="uv-toml-accepts",
        ),
        pytest.param(
            "native-tls = true\n",
            ">=0.13.0",
            None,
            "no uv.toml required-version",
            id="uv-toml-without-range",
        ),
        pytest.param(
            "required-version = [\n",
            ">=0.13.0",
            None,
            "uv.toml does not parse",
            id="unparseable",
        ),
    ),
)
def test_setup_uv_required_version_reads_uv_toml_first(
    uv_toml, tool_uv, passed, fragment, tmp_path, monkeypatch
):
    """uv reads `uv.toml` in place of `[tool.uv]`, and so does the check.

    The `[tool.uv]` range of each case would decide the other way: uv ignores
    it beside a `uv.toml`. The `sync-workflow-pins` gate reads the same file,
    so the check and the gate agree on the range.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "uv.toml").write_text(uv_toml, encoding="UTF-8")
    result = _required_version(tool_uv, "0.12.29")
    assert result.passed is passed
    assert fragment in result.message


def test_setup_uv_required_version_skips_without_workflows():
    """A repository with no workflow has nothing to check."""
    assert check_setup_uv_required_version(_workflows()).passed is None


# ---------------------------------------------------------------------------
# Registry pin cooldown check tests
# ---------------------------------------------------------------------------


COOLDOWN_NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)
"""The clock the cooldown tests read, so that no test crosses a UTC midnight."""

YOUNG_RELEASE = "2026-10-18"
"""A release date inside the `1 week` window at {data}`COOLDOWN_NOW`."""

OLD_RELEASE = "2026-10-01"
"""A release date past the `1 week` window at {data}`COOLDOWN_NOW`."""

VENV_TOOL = ToolSpec(name="dragon-fruit", version="2.0.0", needs_venv=True)
"""A tool installed into the project virtualenv, which reads `[tool.uv]`."""

UVX_TOOL = ToolSpec(name="kiwi", version="1.5.0")
"""A tool installed by `uvx`, which reads no project configuration."""

NPM_TOOL = ToolSpec(name="mango", version="3.1.0", npm=NpmSpec())
"""A tool installed by npm into a scratch prefix."""

BINARY_TOOL = ToolSpec(
    name="fig",
    version="0.9.0",
    binary=BinarySpec(urls={}, checksums={}, archive_format=ArchiveFormat.TAR_GZ),
    source_url="https://github.com/orchard/fig",
)
"""A tool downloaded as a checksum-pinned binary, with no install-time cooldown."""


def _dated(released: str) -> Callable[[ToolSpec], list[Candidate]]:
    """A `tool_candidates` stand-in dating every pinned version at *released*."""
    return lambda spec: [Candidate(spec.version, released, spec.version)]


def _pin_cooldown(
    tool: ToolSpec,
    candidates: Callable[[ToolSpec], list[Candidate]],
    entries: Mapping[str, object] | None = None,
    minimum_release_age: str = "1 week",
    nuitka_active: bool = False,
) -> list[CheckResult]:
    """Run the cooldown check over *tool* alone, its releases from *candidates*."""
    ctx = LintContext(
        config=Config(minimum_release_age=minimum_release_age),
        tool_table={"uv": {"exclude-newer-package": dict(entries or {})}},
        nuitka_active=nuitka_active,
    )
    with patch("repomatic.lint_repo.pins.tool_candidates", side_effect=candidates):
        return check_registry_pin_cooldown(
            ctx, registry={tool.name: tool}, now=COOLDOWN_NOW
        )


@pytest.mark.parametrize(
    "entries",
    (
        pytest.param({}, id="no-entry"),
        pytest.param({"cherry": "0 day"}, id="entry-for-another-package"),
    ),
)
def test_registry_pin_cooldown_warns_without_an_entry(entries):
    """A virtualenv pin inside the window and with no entry fails to install.

    The warning carries all a maintainer needs to act on it: the pin, its
    release date, the day it clears the window, and the entry that admits it
    now, in the freeze form that `sync-uv-lock` prunes once it ages out.
    """
    (result,) = _pin_cooldown(VENV_TOOL, _dated(YOUNG_RELEASE), entries)
    assert result.passed is False
    assert result.message == (
        "`repomatic run dragon-fruit` cannot install 2.0.0, published 2026-10-18,"
        " until 2026-10-25 (in 5 days), when it clears the 1 week cooldown: add"
        ' `dragon-fruit = "2026-10-20T00:00:00Z"` to [tool.uv]'
        " exclude-newer-package to admit it now."
    )


@pytest.mark.parametrize(
    "value",
    (
        pytest.param("2026-10-18T00:00:00Z", id="start-of-the-release-day"),
        pytest.param("2026-10-17", id="bare-date-before-the-release-day"),
        pytest.param("2026-10-01T00:00:00Z", id="weeks-before-the-release"),
        pytest.param("1 week", id="span-older-than-the-release"),
        pytest.param("papaya", id="unparsable"),
    ),
)
def test_registry_pin_cooldown_warns_on_an_entry_older_than_the_release(value):
    """An entry whose cutoff can fall before the upload admits nothing.

    The datasource dates a release to the day, so a cutoff inside that day may
    still exclude the upload, and counts as not admitting it.
    """
    (result,) = _pin_cooldown(VENV_TOOL, _dated(YOUNG_RELEASE), {"dragon-fruit": value})
    assert result.passed is False
    assert 'add `dragon-fruit = "2026-10-20T00:00:00Z"`' in result.message


@pytest.mark.parametrize(
    "entries",
    (
        pytest.param({"dragon-fruit": "2026-10-20T00:00:00Z"}, id="freeze-form"),
        pytest.param({"dragon-fruit": "2026-10-19T00:00:00Z"}, id="end-of-day"),
        pytest.param({"dragon-fruit": "2026-10-18"}, id="bare-release-date"),
        pytest.param({"dragon-fruit": "0 day"}, id="zero-span"),
        pytest.param({"dragon-fruit": "P0D"}, id="zero-iso-span"),
        pytest.param({"dragon-fruit": False}, id="cooldown-lifted"),
        pytest.param({"Dragon_Fruit": "0 day"}, id="other-pep-503-spelling"),
    ),
)
def test_registry_pin_cooldown_passes_on_an_admitting_entry(entries):
    """An entry uv reads as admitting the release lets the install through."""
    (result,) = _pin_cooldown(VENV_TOOL, _dated(YOUNG_RELEASE), entries)
    assert result.passed is True
    assert result.message == (
        "dragon-fruit 2.0.0, published 2026-10-18, is inside the 1 week cooldown"
        " until 2026-10-25 (in 5 days), and its [tool.uv] exclude-newer-package"
        " entry admits it."
    )


@pytest.mark.parametrize("tool", (UVX_TOOL, NPM_TOOL), ids=lambda tool: tool.name)
def test_registry_pin_cooldown_warns_on_a_pin_no_entry_reaches(tool):
    """A `uvx` or npm pin inside the window waits it out, whatever the entries say.

    The warning names no entry: neither install reads one, so suggesting one
    would point at a fix that changes nothing.
    """
    (result,) = _pin_cooldown(tool, _dated(YOUNG_RELEASE), {tool.name: "0 day"})
    assert result.passed is False
    assert result.message.startswith(
        f"`repomatic run {tool.name}` cannot install {tool.version}, published"
        " 2026-10-18, until 2026-10-25 (in 5 days)"
    )
    assert "reads no exclude-newer-package entry" in result.message
    assert " = " not in result.message


@pytest.mark.parametrize(
    "tool", (VENV_TOOL, UVX_TOOL, NPM_TOOL), ids=lambda tool: tool.name
)
def test_registry_pin_cooldown_passes_past_the_window(tool):
    """A pin past the window installs on every backend, with or without entries."""
    (result,) = _pin_cooldown(tool, _dated(OLD_RELEASE))
    assert result.passed is True
    assert result.message == "PyPI and npm tool pins (1) are past the 1 week cooldown."


@pytest.mark.parametrize(
    "candidates",
    (
        pytest.param([], id="lookup-failed"),
        pytest.param(
            [Candidate("9.9.9", YOUNG_RELEASE, "9.9.9")], id="pinned-version-absent"
        ),
        pytest.param([Candidate("2.0.0", "", "2.0.0")], id="undated-release"),
    ),
)
def test_registry_pin_cooldown_skips_an_undated_pin(candidates):
    """A pin the datasource cannot date is indeterminate, never a failure."""
    (result,) = _pin_cooldown(VENV_TOOL, lambda _spec: candidates)
    assert result.passed is None
    assert result.message == (
        "Registry pin cooldown: skipped for dragon-fruit (no release date for the"
        " pinned version)."
    )


def test_registry_pin_cooldown_leaves_binary_tools_alone():
    """A binary pin is never looked up: its download applies no cooldown."""
    lookup = Mock(side_effect=_dated(YOUNG_RELEASE))
    assert _pin_cooldown(BINARY_TOOL, lookup) == []
    lookup.assert_not_called()


@pytest.mark.parametrize("name", sorted(BINARY_BUILD_TOOLS))
@pytest.mark.parametrize(
    ("nuitka_active", "checked"),
    (
        pytest.param(False, False, id="no-binary-build"),
        pytest.param(True, True, id="binary-build"),
    ),
)
def test_registry_pin_cooldown_checks_binary_build_tools_where_they_run(
    name, nuitka_active, checked
):
    """A binary build tool's pin holds back only a project that compiles binaries.

    Elsewhere nothing installs the tool, and the entry the warning names would
    admit a package no job resolves.
    """
    assert name in TOOL_REGISTRY, f"{name} is not a registry tool"
    lookup = Mock(side_effect=_dated(YOUNG_RELEASE))
    results = _pin_cooldown(TOOL_REGISTRY[name], lookup, nuitka_active=nuitka_active)
    assert [result.passed for result in results] == ([False] if checked else [])
    assert lookup.called is checked


def test_registry_pin_cooldown_skips_without_a_cooldown():
    """With no window to clear, nothing is held back and nothing is looked up."""
    lookup = Mock(side_effect=_dated(YOUNG_RELEASE))
    (result,) = _pin_cooldown(VENV_TOOL, lookup, minimum_release_age="0 days")
    assert result.passed is None
    assert "skipped" in result.message
    lookup.assert_not_called()


def test_registry_pin_cooldown_never_fails_the_run():
    """Every registry pin inside the window warns, and `lint-repo` still passes."""
    check = _roster_check("registry-pin-cooldown")
    assert check.fatal is False
    today = datetime.now(UTC).date().isoformat()
    ctx = LintContext()
    with patch("repomatic.lint_repo.pins.tool_candidates", side_effect=_dated(today)):
        findings = _findings(ctx)
        assert not _fails(ctx)
    assert any(
        r.passed is False and r.message.startswith("`repomatic run ")
        for r in findings["registry-pin-cooldown"]
    )


# --- Undeclared labels check unit tests ---


def _labels_payload(*names: str) -> list[dict[str, str]]:
    """A `GET /repos/{repo}/labels` payload carrying *names*."""
    return [{"name": name, "color": "ffffff", "description": ""} for name in names]


def _declaring(*names: str) -> LintContext:
    """A context whose configured label sources declare *names*."""
    ctx = LintContext(repo="owner/repo")
    ctx.__dict__["declared_labels"] = frozenset(names)
    return ctx


def test_undeclared_labels_detected():
    """Report a label the repository carries that no source declares."""
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.return_value = _labels_payload("🐛 bug", "📦 manager: nala")
        result = check_undeclared_labels(_declaring("🐛 bug"))
    assert result.passed is False
    assert "📦 manager: nala" in result.message
    # The declared one is never named as an orphan.
    assert "🐛 bug" not in result.message


def test_undeclared_labels_warns_before_deleting():
    """The finding carries the usage count step, not just the names.

    Deleting a label detaches every item carrying it, so a check that only
    named the orphans would invite exactly the loss it exists to prevent.
    """
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.return_value = _labels_payload("📦 dependencies")
        result = check_undeclared_labels(_declaring("🐛 bug"))
    assert result.passed is False
    assert "detaches" in result.message
    assert "search/issues" in result.message


def test_undeclared_labels_clean():
    """No finding when every label on the repository is declared."""
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        mock_gh.return_value = _labels_payload("🐛 bug", "🤖 ci")
        declared = _declaring("🐛 bug", "🤖 ci", "❔ question")
        result = check_undeclared_labels(declared)
    assert result.passed is True
    # A declared label the repository lacks is the sync's job, not a finding.
    assert "❔ question" not in result.message


def test_undeclared_labels_skips_on_an_unreadable_api():
    """An unreachable API is indeterminate, never a red run."""
    with patch("repomatic.lint_repo.repo.gh_json", return_value=None):
        result = check_undeclared_labels(_declaring("🐛 bug"))
    assert result.passed is None
    assert "skipped" in result.message


def test_undeclared_labels_is_advisory():
    """The check never fails the command.

    A repository may legitimately carry a hand-made label, and deleting one is
    a judgement call. Both make a red run the wrong answer.
    """
    assert _roster_check("undeclared-labels").fatal is False


def test_declared_label_names_reads_the_bundled_profiles():
    """The default profile is always read, the awesome one only for a list."""
    config = Config()
    plain = declared_label_names(config, is_awesome=False)
    awesome = declared_label_names(config, is_awesome=True)
    assert "🐛 bug" in plain
    assert "🆕 new link" not in plain
    assert awesome > plain
    assert "🆕 new link" in awesome


def test_declared_labels_follow_the_repository_name():
    """An `awesome-*` repository reads the awesome profile too."""
    assert LintContext(repo_name="awesome-fruits").is_awesome
    assert not LintContext(repo_name="fruits").is_awesome


def test_declared_label_names_excludes_rename_sources():
    """A `rename-from` value is not a declaration.

    It names a label expected to stop existing, so counting it as declared
    would hide the orphan left behind when the rename does not fire. That is
    how `meta-package-manager` carried `📦 dependencies` and its 864 items
    unreported for six months.
    """
    names = _names_in_labelmaker_config(
        serialize_inline_labels([
            {
                "name": "🔗 dependencies",
                "color": "9daf0d",
                "rename-from": ["📦 dependencies"],
            }
        ])
    )
    assert names == {"🔗 dependencies"}


LEMON_CONFIG = {
    "profiles": {"default": {"labels": [{"name": "🍋 lemon", "color": "fff44f"}]}}
}
"""One label definition, serialized below into each format `labelmaker` reads."""

LEMON_YAML = yaml.safe_dump(LEMON_CONFIG, allow_unicode=True)


@pytest.mark.parametrize(
    ("filename", "text"),
    [
        pytest.param(
            "citrus.toml", serialize_inline_labels([{"name": "🍋 lemon"}]), id="toml"
        ),
        pytest.param("citrus.json", json.dumps(LEMON_CONFIG), id="json"),
        # Plain JSON is valid JSON5, the subset read without a JSON5 parser.
        pytest.param("citrus.json5", json.dumps(LEMON_CONFIG), id="json5"),
        pytest.param("citrus.yaml", LEMON_YAML, id="yaml"),
        pytest.param("citrus.yml", LEMON_YAML, id="yml"),
        # `labelmaker` matches the extension case-insensitively.
        pytest.param("CITRUS.YAML", LEMON_YAML, id="uppercase"),
        # A profile or a label of the wrong shape, and a blank name, declare nothing.
        pytest.param(
            "citrus.json",
            json.dumps({
                "profiles": {
                    "default": {
                        "labels": [{"name": "🍋 lemon"}, "lime", {"name": "  "}]
                    },
                    "orchard": ["kiwi"],
                }
            }),
            id="malformed-entries",
        ),
    ],
)
def test_names_in_labelmaker_config_reads_every_labelmaker_format(filename, text):
    """Each format `labelmaker` reads declares its labels.

    `sync-labels` applies an extra label file in any of them, so a TOML-only
    reader would call every label of a JSON or YAML file an orphan.
    """
    assert _names_in_labelmaker_config(text, filename=filename) == {"🍋 lemon"}


@pytest.mark.parametrize(
    ("filename", "text"),
    [
        pytest.param("citrus.toml", "this is not = valid = toml", id="broken-toml"),
        # JSON5 beyond the JSON subset: a comment, unquoted keys, a trailing comma.
        pytest.param(
            "citrus.json5",
            '// orchard\n{profiles: {default: {labels: [{name: "🍋 lemon"},]}}}',
            id="json5-syntax",
        ),
        pytest.param("citrus.yaml", "- lemon\n- lime\n", id="not-a-mapping"),
        pytest.param("citrus.cfg", "[profiles]", id="unknown-extension"),
    ],
)
def test_names_in_labelmaker_config_rejects_an_unreadable_file(filename, text):
    """A definition this module cannot read raises instead of declaring nothing.

    An empty answer would call every label of that file an orphan.
    """
    with pytest.raises(LabelConfigError, match="citrus"):
        _names_in_labelmaker_config(text, filename=filename)


def test_declared_label_names_reads_a_yaml_extra_labels_file(tmp_path):
    """A committed `extra-labels/` file counts whatever its format."""
    extra_dir = tmp_path / "extra-labels"
    extra_dir.mkdir()
    (extra_dir / "citrus.yaml").write_text(LEMON_YAML, encoding="UTF-8")
    names = declared_label_names(Config(), is_awesome=False, root=tmp_path)
    assert "🍋 lemon" in names
    assert "🐛 bug" in names


def test_undeclared_labels_skips_on_an_unreadable_label_file(tmp_path, monkeypatch):
    """A definition that cannot be read leaves the check skipped.

    A short declared set would call every label of that file an orphan. The set
    resolves to unknown instead, and the check reports skipped without reading
    the repository's labels.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "extra-labels").mkdir()
    # JSON5 syntax, which `labelmaker` reads and this module has no parser for.
    (tmp_path / "extra-labels" / "citrus.json5").write_text(
        '{profiles: {default: {labels: [{name: "lime"},]}}}', encoding="UTF-8"
    )
    config = Config()
    with pytest.raises(LabelConfigError, match="citrus"):
        declared_label_names(config, is_awesome=False)
    assert _resolve_declared_labels(config, is_awesome=False) is None

    check = _roster_check("undeclared-labels")
    ctx = LintContext(repo="owner/repo", config=config)
    assert check.applies(ctx)
    with patch("repomatic.lint_repo.repo.gh_json") as mock_gh:
        (result,) = check.results(ctx)
    mock_gh.assert_not_called()
    assert result.passed is None
    assert "skipped" in result.message
