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
"""Tests for bundled configuration templates and repository initialization."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import subprocess
from datetime import date, timedelta
from importlib.resources import as_file, files
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
import tomlrt
import yaml
from click.testing import CliRunner
from packaging.version import InvalidVersion, Version

from repomatic import __version__
from repomatic.bundle import get_data_content
from repomatic.changelog import CHANGELOG_HEADER, HEADING_PARTS_PATTERN, Changelog
from repomatic.checks import CheckResult
from repomatic.cli.main import repomatic
from repomatic.cli.repo import _emit_upgrade_report, init as init_command
from repomatic.components import (
    ALL_WORKFLOW_FILES,
    BARE_INIT_COMPONENTS,
    COMPONENTS,
    COMPONENTS_BY_NAME,
    EPHEMERAL_TARGETS,
    RELEASE_ENGINE_WORKFLOWS,
    REMOVED_ASSETS,
    REUSABLE_WORKFLOWS,
    SKILL_FILENAME,
    BundledComponent,
    FileEntry,
    GeneratedComponent,
    InitDefault,
    RemovedAsset,
    RepoScope,
    RepoTraits,
    SyncMode,
    ToolConfigComponent,
    _skill_dir,
    _skill_target,
    _subagent_target,
    parse_component_entries,
)
from repomatic.config import Config, WorkflowConfig, load_repomatic_config
from repomatic.deps.pins import Candidate, UpstreamRefPin
from repomatic.http import FetchError
from repomatic.init import run as init_run, tool_config, upgrade as init_upgrade
from repomatic.init.local_edits import shipped_files
from repomatic.init.removed_assets import detect_removed_assets
from repomatic.init.run import (
    UPGRADE_RECORD,
    DeletionPolicy,
    InitResult,
    ReportSection,
    _writer,
    run_init,
)
from repomatic.init.tool_config import (
    PYPROJECT_FMT_TOOL_ORDER,
    TOOL_CONFIG_COMPONENTS,
    adopted_ongoing_configs,
    init_config,
    merge_tool_config,
)
from repomatic.init.upgrade import (
    UpgradeTarget,
    _select_cooldown_pin,
    default_version_pin,
    github_yaml_texts,
    highest_upstream_pin,
    resolve_default_pin,
    resolve_upgrade_target,
    resolve_workflow_pin,
    upgrade_command,
    upgrade_report,
)
from repomatic.skills import SKILL_PHASE_ORDER, SKILL_PHASES, UPGRADE_SKILL
from repomatic.tooling.registry import TOOL_REGISTRY
from repomatic.tooling.runner import run_tool
from repomatic.upstream import AWESOME_TEMPLATE_URL_RE
from tests.conftest import (
    PROJECT_ROOT,
    assert_shipped_text_reads_true_downstream,
    run_git,
    seed_commit,
    skip_unless_tool_runs,
)

# Convenience set for tests that check opt-in workflow membership.
_OPT_IN_IDS = frozenset(
    f.file_id for f in COMPONENTS_BY_NAME["workflows"].files if f.config_key
)


def written_file_count(entry: FileEntry) -> int:
    """Count the files one registry entry writes: a whole tree, else one.

    A tree entry is a skill folder, which can ship `references/` pages and
    other resources beside its `SKILL.md`. A test that counted the entry itself
    would fail the day a skill gains one.
    """
    if not entry.tree:
        return 1
    count = 0
    folders = [files("repomatic.data").joinpath(entry.source)]
    while folders:
        for child in folders.pop().iterdir():
            if child.name in ("__init__.py", "__pycache__"):
                continue
            if child.is_dir():
                folders.append(child)
            else:
                count += 1
    return count


@pytest.fixture
def toml_file(tmp_path: Path):
    """Return a factory writing TOML content to a scratch `pyproject.toml`.

    Replaces the `NamedTemporaryFile(delete=False)` plus manual `unlink()`
    dance: pytest removes `tmp_path` whether or not the test passes, so a
    failing assertion no longer leaks the file. Each call gets its own
    directory, so a test may seed several projects.
    """
    made: list[Path] = []

    def write(content: str) -> Path:
        directory = tmp_path / f"project-{len(made)}"
        directory.mkdir()
        path = directory / "pyproject.toml"
        path.write_text(content, encoding="UTF-8")
        made.append(path)
        return path

    return write


@pytest.fixture
def pin_build(monkeypatch: pytest.MonkeyPatch):
    """Return a factory pinning the running build `init` reports itself as.

    `run_init` and `resolve_default_pin` read the package's `__version__` and
    `__git_tag_sha__` to decide which upstream ref to write downstream, so
    almost every pin test has to stage both.
    """

    def pin(
        version: str = "7.4.2",
        sha: str | None = "a" * 40,
        candidates: list[Candidate] | None = None,
        tag_sha: str | None = None,
    ) -> None:
        monkeypatch.setattr(init_upgrade, "__version__", version)
        monkeypatch.setattr(init_upgrade, "__git_tag_sha__", sha)
        if candidates is not None:
            monkeypatch.setattr(
                init_upgrade, "github_candidates", lambda _url: candidates
            )
        if tag_sha is not None:
            monkeypatch.setattr(
                init_upgrade,
                "resolve_tag_to_sha",
                lambda _url, tag: tag_sha if tag == "v7.4.1" else None,
            )

    return pin


@pytest.fixture(autouse=True)
def _offline_cooldown_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer the cooldown's release lookup with nothing, as an offline run does.

    A development build never makes that lookup, and CI tests only development
    builds. A distribution building a release does make it, so its tests would
    depend on the network and on the age of that release. A test that exercises
    the cooldown installs its own datasource over this one.
    """
    monkeypatch.setattr(init_upgrade, "github_candidates", lambda *_args, **_kwargs: [])


# --- Bundled data and export tests ---


def _sync_tool_config(content: str, comp) -> str | None:
    """Drive the ongoing sync of *comp* from raw content, whatever its mode."""
    return tool_config._update_tool_config(tomlrt.loads(content), content, comp)


@pytest.mark.parametrize(
    "comp",
    [c for c in COMPONENTS if not isinstance(c, ToolConfigComponent)],
    ids=lambda c: c.name,
)
def test_every_component_has_a_writer(comp) -> None:
    """Every component `run_init` can select resolves to a writer.

    Tool configs are merged in one pass of their own, so they are left out. A
    component added to the registry without a writer would otherwise fail only
    on its first selection.
    """
    assert _writer(comp) is not None


@pytest.mark.parametrize(
    ("scope", "is_awesome", "is_python", "is_package", "expected"),
    [
        # ALL matches every trait combination.
        ("ALL", False, False, False, True),
        ("ALL", False, True, False, True),
        ("ALL", False, True, True, True),
        ("ALL", True, False, False, True),
        # AWESOME_ONLY matches awesome repos regardless of Python status.
        ("AWESOME_ONLY", False, False, False, False),
        ("AWESOME_ONLY", False, True, False, False),
        ("AWESOME_ONLY", False, True, True, False),
        ("AWESOME_ONLY", True, False, False, True),
        # PYTHON_ONLY matches any Python repo, virtual project included.
        ("PYTHON_ONLY", False, False, False, False),
        ("PYTHON_ONLY", False, True, False, True),
        ("PYTHON_ONLY", False, True, True, True),
        ("PYTHON_ONLY", True, False, False, False),
        # PACKAGE_ONLY additionally rejects the virtual project.
        ("PACKAGE_ONLY", False, False, False, False),
        ("PACKAGE_ONLY", False, True, False, False),
        ("PACKAGE_ONLY", False, True, True, True),
        ("PACKAGE_ONLY", True, False, False, False),
    ],
)
def test_repo_scope_matches(
    scope: str, is_awesome: bool, is_python: bool, is_package: bool, expected: bool
) -> None:
    """Verify RepoScope.matches returns correct results for all combinations."""
    traits = RepoTraits(
        is_awesome=is_awesome, is_python=is_python, is_package=is_package
    )
    assert RepoScope[scope].matches(traits) is expected


def test_init_help_lists_all_components() -> None:
    """Verify the init command help text lists every registered component."""
    help_text = init_command.help
    assert help_text is not None
    for name in COMPONENTS_BY_NAME:
        assert name in help_text, f"Component {name!r} missing from init help text"


def test_supported_config_types() -> None:
    """Verify that expected config types are registered as ToolConfigComponent."""
    for name in ("ty", "ruff", "pytest", "bumpversion", "typos"):
        assert isinstance(COMPONENTS_BY_NAME[name], ToolConfigComponent)


def test_config_type_has_required_fields() -> None:
    """Verify that each tool config component has all required fields."""
    for comp in COMPONENTS:
        if not isinstance(comp, ToolConfigComponent):
            continue
        assert comp.source_file
        assert comp.tool_section
        assert comp.description


@pytest.mark.parametrize(
    "config_type",
    sorted(c.name for c in COMPONENTS if isinstance(c, ToolConfigComponent)),
)
def test_returns_non_empty_string(config_type: str) -> None:
    """Verify that the bundled template is a non-empty string."""
    comp = COMPONENTS_BY_NAME[config_type]
    assert isinstance(comp, ToolConfigComponent)
    content = get_data_content(comp.source_file)
    assert isinstance(content, str)
    assert len(content) > 0


@pytest.mark.parametrize(
    "config_type",
    sorted(c.name for c in COMPONENTS if isinstance(c, ToolConfigComponent)),
)
def test_returns_valid_toml(config_type: str) -> None:
    """Verify that the returned content is valid TOML."""
    comp = COMPONENTS_BY_NAME[config_type]
    assert isinstance(comp, ToolConfigComponent)
    content = get_data_content(comp.source_file)
    parsed = tomlrt.loads(content)
    assert isinstance(parsed, dict)


@pytest.mark.parametrize(
    "config_type",
    sorted(c.name for c in COMPONENTS if isinstance(c, ToolConfigComponent)),
)
def test_native_format_no_tool_prefix(config_type: str) -> None:
    """Verify that native format does not have [tool.X] prefix."""
    comp = COMPONENTS_BY_NAME[config_type]
    assert isinstance(comp, ToolConfigComponent)
    content = get_data_content(comp.source_file)
    parsed = tomlrt.loads(content)
    # Native format should NOT have a "tool" key at the root.
    assert "tool" not in parsed


_RUNTIME_FRAGMENTS = ("octicons.toml", "release.yaml", "vt-trend-chart.js")
"""Bundled files the package loads at runtime, and `init` never copies as-is.

`octicons.toml` is the title octicon registry that the `title-octicons` check
of `lint-repo` reads. `release.yaml` is the canonical caller
`repomatic.github.workflow_sync` reads to assemble each downstream
`release.yaml`. `vt-trend-chart.js` is the detections chart script
`repomatic.release.binaries_page.render_chart_section` splices into
`docs/binaries.md`. A new fragment is added here explicitly, so the data-file
tests below stay authoritative.
"""


def registered_data_files() -> list[str]:
    """Every top-level data file the package claims, sorted.

    The non-tree sources of the components, the tool config templates, the
    tool-runner defaults and problem matchers, and the runtime fragments.
    """
    claimed = {f.source for c in COMPONENTS for f in c.files if not f.tree}
    claimed |= {c.source_file for c in COMPONENTS if isinstance(c, ToolConfigComponent)}
    claimed |= {
        spec.default_config for spec in TOOL_REGISTRY.values() if spec.default_config
    }
    claimed |= {
        spec.problem_matcher for spec in TOOL_REGISTRY.values() if spec.problem_matcher
    }
    return sorted(claimed | set(_RUNTIME_FRAGMENTS))


@pytest.mark.parametrize("filename", registered_data_files())
def test_registered_data_file_loadable(filename: str) -> None:
    """Verify every registered data file can be loaded (no dangling symlinks)."""
    content = get_data_content(filename)
    assert len(content) > 0


@pytest.mark.parametrize(
    "comp",
    [c for c in COMPONENTS if isinstance(c, ToolConfigComponent)],
    ids=lambda c: c.name,
)
def test_native_templates_separate_header(comp: ToolConfigComponent) -> None:
    """Verify a template's file-level header ends with a blank line.

    The separator is what `repomatic.init.tool_config._strip_header_comments`
    keys on to tell a header apart from a comment documenting the first key,
    the two being otherwise identical: a comment run at the top of the file.
    Running the header straight into a key hides the key's own documentation
    behind the same rule that drops the header, so it never reaches a
    downstream `pyproject.toml`.
    """
    lines = get_data_content(comp.source_file).splitlines()
    header_end = 0
    while header_end < len(lines) and lines[header_end].lstrip().startswith("#"):
        header_end += 1
    if not header_end:
        return
    assert header_end < len(lines), f"{comp.source_file} is all header"
    assert not lines[header_end].strip(), (
        f"{comp.source_file}: header runs into {lines[header_end]!r}. "
        "Separate it with a blank line, or the first key's comment is dropped."
    )


@pytest.mark.parametrize(
    "comp",
    [c for c in COMPONENTS if isinstance(c, ToolConfigComponent)],
    ids=lambda c: c.name,
)
def test_strip_header_comments_keeps_key_comments(comp: ToolConfigComponent) -> None:
    """Verify stripping removes the header and every comment below it survives.

    The second half is the one that bites: skipping to the first non-comment
    line also passes the "header is gone" check, while silently taking the
    first key's documentation with it.
    """
    source = get_data_content(comp.source_file)
    stripped = tool_config._strip_header_comments(source)
    # Stripping only ever removes a prefix.
    assert source.endswith(stripped)
    assert "Native format" not in stripped

    lines = source.splitlines()
    header_end = 0
    while header_end < len(lines) and lines[header_end].lstrip().startswith("#"):
        header_end += 1
    # Every comment written below the header documents a key, so it belongs in
    # the `[tool.X]` section: a downstream pyproject.toml has no other source
    # of documentation for a key it did not write itself.
    for line in lines[header_end:]:
        if line.lstrip().startswith("#"):
            assert line in stripped, f"{comp.source_file}: dropped key comment {line!r}"


# Keys intentionally different between template and repomatic's own pyproject.toml.
# - ``exclude``: key exists only in the template (for downstream), not in own config.
# - ``superset``: every template list entry must appear in own config, but own may
#   have extras.
_TEMPLATE_EXCLUDE_KEYS: dict[str, frozenset[str]] = {
    "bumpversion": frozenset({"current_version"}),
    # The template ships the coverage ratchet disabled (`fail_under = 0`), so
    # adopting a repomatic release never fails a downstream build on a floor
    # its author never picked. This repository sets its own.
    "coverage": frozenset({"fail_under"}),
    "pytest": frozenset({"addopts"}),
    "ruff": frozenset({"extend-include"}),
    "ty": frozenset(),
    "typos": frozenset(),
}
_TEMPLATE_SUPERSET_KEYS: dict[str, frozenset[str]] = {
    "bumpversion": frozenset({"files"}),
    "coverage": frozenset(),
    # A project declares its own markers beside the `once` marker of the template.
    "pytest": frozenset({"markers"}),
    # The flake8-copyright rule checks for the GPL header of this repository's
    # own copyright holder, so the rule and its pattern stay out of the template.
    "ruff": frozenset({"extend-select"}),
    "ty": frozenset(),
    "typos": frozenset({"extend-ignore-re"}),
}


_SCOPE_SPECIFIC_CONFIGS = frozenset({"lychee"})
"""ToolConfigComponents with non-ALL scope whose templates are intentionally
different from repomatic's own config (e.g., awesome-only lychee excludes
crawler-blocking sites, while repomatic's lychee excludes GitHub URLs)."""


@pytest.mark.parametrize(
    "config_type",
    sorted(
        c.name
        for c in COMPONENTS
        if isinstance(c, ToolConfigComponent) and c.name not in _SCOPE_SPECIFIC_CONFIGS
    ),
)
def test_template_matches_own_pyproject(config_type: str) -> None:
    """Verify bundled template stays in sync with repomatic's own config.

    Template keys (minus intentional exclusions) must match the corresponding
    ``[tool.*]`` section. List keys marked as superset require every template
    entry to appear in own config, but own config may have extras.

    Scope-specific configs (e.g., lychee for awesome repos) are excluded
    because their templates are intentionally different from repomatic's own.
    """
    comp = COMPONENTS_BY_NAME[config_type]
    assert isinstance(comp, ToolConfigComponent)
    template = tomlrt.loads(get_data_content(comp.source_file))

    project_root = Path(__file__).resolve().parent.parent
    tool_sections = tomlrt.loads(
        (project_root / "pyproject.toml").read_text(encoding="UTF-8")
    ).get("tool", {})
    if config_type not in tool_sections:
        # Repo relies on the bundled default at runtime; no [tool.X] to compare.
        pytest.skip(f"No [tool.{config_type}] in pyproject.toml")
    own_config = tool_sections[config_type]

    exclude = _TEMPLATE_EXCLUDE_KEYS.get(config_type, frozenset())
    superset = _TEMPLATE_SUPERSET_KEYS.get(config_type, frozenset())

    def assert_subset(tmpl: dict, own: dict, path: str = "") -> None:
        for key, value in tmpl.items():
            full = f"{path}.{key}" if path else key
            if key in exclude:
                continue
            if key in superset:
                for entry in value:
                    assert entry in own[key], (
                        f"Template entry missing from [tool.{config_type}] "
                        f"{full}: {entry}"
                    )
                continue
            assert key in own, (
                f"Template key {full!r} missing from "
                f"[tool.{config_type}] in pyproject.toml"
            )
            if isinstance(value, dict):
                assert_subset(value, own[key], full)
            else:
                assert own[key] == value, (
                    f"[tool.{config_type}] {full!r}: "
                    f"expected {value!r}, got {own[key]!r}"
                )

    assert_subset(template, own_config)


# --- Bundled tool-config template tests ---


def _template(filename: str) -> dict:
    """Parse a bundled tool-config template into a plain mapping."""
    return tomlrt.loads(get_data_content(filename))


def _lookup(parsed: dict, key: str):
    """Resolve a dotted key path through nested tables."""
    for part in key.split("."):
        parsed = parsed[part]
    return parsed


@pytest.mark.parametrize(
    ("template", "key", "expected"),
    (
        ("ruff.toml", "preview", True),
        ("ruff.toml", "fix", True),
        ("ruff.toml", "unsafe-fixes", False),
        ("ruff.toml", "show-fixes", True),
        ("ruff.toml", "lint.future-annotations", True),
        ("ruff.toml", "format.docstring-code-format", True),
        ("ty.toml", "rules.unsound-return", "error"),
        # Collection stays inside the test suite, so pytest never descends into
        # an installed copy of the package.
        ("pytest.toml", "testpaths", ["tests"]),
        ("pytest.toml", "xfail_strict", True),
        # A hung test dumps its tracebacks long before the job times out.
        ("pytest.toml", "faulthandler_timeout", "300"),
        # Coverage measurement and reporting, moved out of the pytest addopts
        # so they sit where coverage.py itself reads them.
        ("coverage.toml", "run.branch", True),
        ("coverage.toml", "report.precision", 2),
        # The ratchet ships disabled: a downstream repo opts in by raising it.
        ("coverage.toml", "report.fail_under", 0),
        # Workflows, agents and skills all live under hidden directories.
        ("typos.toml", "files.ignore-hidden", False),
    ),
)
def test_template_setting(template: str, key: str, expected) -> None:
    """A bundled template pins the setting every downstream repo inherits."""
    assert _lookup(_template(template), key) == expected


@pytest.mark.parametrize(
    ("template", "key", "member"),
    (
        ("ruff.toml", "lint.ignore", "D400"),
        ("ruff.toml", "lint.ignore", "ERA001"),
        ("pytest.toml", "addopts", "--durations=10"),
        ("pytest.toml", "addopts", "--cov-report=term"),
        ("pytest.toml", "addopts", "--numprocesses=logical"),
        ("pytest.toml", "addopts", "--import-mode=importlib"),
        ("bumpversion.toml", "current_version", "0"),
        # Walking hidden files reaches `.git`, which `--write-changes` must
        # never touch.
        ("typos.toml", "files.extend-exclude", ".git"),
    ),
)
def test_template_list_contains(template: str, key: str, member: str) -> None:
    """A bundled template carries the entry downstream repos depend on."""
    assert member in _lookup(_template(template), key)


def test_pytest_template_registers_once_marker() -> None:
    """The `once` marker the test workflow filters on must be declared."""
    markers = _template("pytest.toml")["markers"]
    assert any(marker.startswith("once:") for marker in markers)


def test_bumpversion_template_has_required_settings() -> None:
    """Bumpversion needs these three keys to run unattended in CI."""
    parsed = _template("bumpversion.toml")
    assert {"current_version", "allow_dirty", "ignore_missing_files"} <= set(parsed)


def test_bumpversion_template_declares_files() -> None:
    """A bumpversion config with no file patterns would bump nothing."""
    files = _template("bumpversion.toml")["files"]
    assert isinstance(files, list)
    assert files


# --- pyproject.toml merging tests ---


BARE_PYPROJECT = '[project]\nname = "test"\nversion = "0.1.0"\n'
"""A minimal PEP 621 project, the starting point for every merge test."""


def write_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repomatic: str = ""
) -> Path:
    """Write `BARE_PYPROJECT` with *repomatic* as `[tool.repomatic]`, and enter it.

    :return: The `pyproject.toml` path, for a test that rewrites it later.
    """
    pyproject = tmp_path / "pyproject.toml"
    table = f"\n[tool.repomatic]\n{repomatic}" if repomatic else ""
    pyproject.write_text(BARE_PYPROJECT + table, encoding="UTF-8")
    monkeypatch.chdir(tmp_path)
    return pyproject


def run_init_here(tmp_path: Path, **kwargs) -> InitResult:
    """Run `init` into *tmp_path* with the config of the current directory."""
    return run_init(output_dir=tmp_path, config=load_repomatic_config(), **kwargs)


@pytest.mark.parametrize(
    ("config_type", "expected"),
    (
        pytest.param("ty", "[tool.ty]", id="root-section"),
        # tomlrt preserves the template's native dotted-key style.
        pytest.param("ruff", "lint.ignore", id="dotted-subsection"),
        pytest.param("bumpversion", "[[tool.bumpversion.files]]", id="array-section"),
        # The bumpversion template carries inline comments on its config values.
        pytest.param(
            "bumpversion",
            "# Update version in [project] section.",
            id="template-comment",
        ),
    ),
)
def test_init_config_merges_template(toml_file, config_type, expected) -> None:
    """Merging a template into a bare pyproject keeps its native TOML shape."""
    result = init_config(config_type, toml_file(BARE_PYPROJECT))
    assert result is not None
    assert expected in result


def test_init_config_lychee_preserves_other_sections(toml_file) -> None:
    """Lychee init merges [tool.lychee] without stripping unrelated sections."""
    result = init_config(
        "lychee",
        toml_file(
            "[tool.gitleaks]\n"
            "[tool.gitleaks.allowlist]\n"
            'description = "false positives"\n'
            'commits = ["abc123"]\n'
        ),
    )
    assert result is not None
    parsed = tomlrt.loads(result)
    # Lychee was added.
    assert "lychee" in parsed["tool"]


@pytest.mark.parametrize(
    ("content", "expected"),
    (
        pytest.param("", set(), id="no-tool-table"),
        pytest.param('[project]\nname = "papaya"\n', set(), id="project-only"),
        pytest.param("[tool.typos]\n", {"typos"}, id="ongoing-adopted"),
        pytest.param("[tool.ruff]\n", set(), id="bootstrap-stays-out"),
        pytest.param("[tool.gitleaks]\n", set(), id="unmanaged-section"),
        pytest.param(
            "[tool.typos]\n[tool.uv]\n[tool.bumpversion]\n[tool.ty]\n",
            {"typos", "uv", "bumpversion"},
            id="every-ongoing-config",
        ),
    ),
)
def test_adopted_ongoing_configs(
    tmp_path: Path, content: str, expected: set[str]
) -> None:
    """A section already on disk re-enters the bare-init set, if it is ONGOING.

    `EXPLICIT` keeps `init` from pushing a tool config onto a repository that
    never asked for one; it must not also stop the ongoing sync of a section the
    repository already carries. `BOOTSTRAP` templates stay out either way: the
    repository owns them outright after the first write.
    """
    (tmp_path / "pyproject.toml").write_text(content, encoding="UTF-8")
    assert adopted_ongoing_configs(tmp_path) == expected


def test_adopted_ongoing_configs_without_pyproject(tmp_path: Path) -> None:
    """A repository with no pyproject.toml adopts nothing."""
    assert adopted_ongoing_configs(tmp_path) == set()


def test_adopted_ongoing_configs_are_explicit_and_ongoing(tmp_path: Path) -> None:
    """Whatever the helper returns is an EXPLICIT, ONGOING tool config.

    Guards the invariant against a registry edit that flips a component's
    `init_default` or `sync_mode` without revisiting this selection path.
    """
    sections = "\n".join(
        f"[{comp.tool_section}]"
        for comp in COMPONENTS
        if isinstance(comp, ToolConfigComponent)
    )
    (tmp_path / "pyproject.toml").write_text(sections + "\n", encoding="UTF-8")

    adopted = adopted_ongoing_configs(tmp_path)
    assert adopted
    for name in adopted:
        comp = COMPONENTS_BY_NAME[name]
        assert isinstance(comp, ToolConfigComponent)
        assert comp.init_default is InitDefault.EXPLICIT
        assert comp.sync_mode is SyncMode.ONGOING


def test_uv_component_uses_overlay_ongoing() -> None:
    """The uv tool config is an ongoing overlay, not a full-section rebuild."""
    comp = COMPONENTS_BY_NAME["uv"]
    assert isinstance(comp, ToolConfigComponent)
    assert comp.tool_section == "tool.uv"
    assert comp.sync_mode == SyncMode.ONGOING
    assert comp.overlay is True


def test_init_config_uv_overlay_noop_when_pins_match(toml_file) -> None:
    """A [tool.uv] already carrying the canonical pins is a no-op.

    The overlay updates owned keys in place, so a section whose pins already
    match the template returns no change. A regression to the rebuild-and-graft
    path would reorder the owned keys ahead of the project's keys and return a
    diff, failing this fixpoint guard.
    """
    pins = tomlrt.loads(get_data_content("uv.toml"))
    content = (
        '[project]\nname = "papaya"\nversion = "1.0.0"\n\n'
        "[tool.uv]\n"
        f'required-version = "{pins["required-version"]}"\n'
        'dependency-groups.docs = { requires-python = ">= 3.14" }\n'
        'sources.mango = { git = "https://github.com/example/mango", '
        'branch = "main" }\n'
        f'exclude-newer = "{pins["exclude-newer"]}"\n'
        'exclude-newer-package = { mango = "0 day" }\n'
        'build-backend.module-root = ""\n'
    )
    path = toml_file(content)
    assert init_config("uv", path) is None


def test_init_config_uv_overlay_updates_stale_pins_in_place(toml_file) -> None:
    """Stale uv pins are updated in place, preserving order and local keys."""
    pins = tomlrt.loads(get_data_content("uv.toml"))
    content = (
        '[project]\nname = "papaya"\nversion = "1.0.0"\n\n'
        "[tool.uv]\n"
        'required-version = ">=0.10.0,<0.11"\n'
        'dependency-groups.docs = { requires-python = ">= 3.14" }\n'
        'sources.mango = { git = "https://github.com/example/mango", '
        'branch = "main" }\n'
        'exclude-newer = "3 days"\n'
        'exclude-newer-package = { mango = "0 day" }\n'
        'build-backend.module-root = ""\n'
    )
    path = toml_file(content)
    result = init_config("uv", path)
    assert result is not None
    uv = tomlrt.loads(result)["tool"]["uv"]
    # Owned pins moved to the canonical template values.
    assert uv["required-version"] == pins["required-version"]
    assert uv["exclude-newer"] == pins["exclude-newer"]
    # Key order is preserved, so the section stays a pyproject-fmt fixpoint.
    assert list(uv.keys()) == [
        "required-version",
        "dependency-groups",
        "sources",
        "exclude-newer",
        "exclude-newer-package",
        "build-backend",
    ]
    # Project-owned keys are untouched.
    assert uv["sources"]["mango"]["git"] == "https://github.com/example/mango"
    assert uv["exclude-newer-package"]["mango"] == "0 day"
    assert uv["build-backend"]["module-root"] == ""


def test_init_config_uv_overlay_appends_missing_pins(toml_file) -> None:
    """A [tool.uv] lacking the pins gets both appended, local keys intact."""
    pins = tomlrt.loads(get_data_content("uv.toml"))
    content = (
        '[project]\nname = "papaya"\nversion = "1.0.0"\n\n'
        "[tool.uv]\n"
        'sources.mango = { git = "https://github.com/example/mango", '
        'branch = "main" }\n'
        'exclude-newer-package = { mango = "0 day" }\n'
    )
    path = toml_file(content)
    result = init_config("uv", path)
    assert result is not None
    uv = tomlrt.loads(result)["tool"]["uv"]
    assert uv["required-version"] == pins["required-version"]
    assert uv["exclude-newer"] == pins["exclude-newer"]
    # Project-owned keys survive the overlay.
    assert uv["sources"]["mango"]["git"] == "https://github.com/example/mango"
    assert uv["exclude-newer-package"]["mango"] == "0 day"


@pytest.mark.parametrize(
    ("uv_table", "repomatic_table", "expected"),
    [
        pytest.param(
            '[tool.uv]\nexclude-newer = "1 week"\n',
            "",
            Config.minimum_release_age,
            id="default-window",
        ),
        pytest.param(
            '[tool.uv]\nexclude-newer = "1 week"\n',
            '[tool.repomatic]\nminimum-release-age = "7 days"\n',
            "7 days",
            id="window-spelled-another-way",
        ),
        pytest.param(
            "",
            '[tool.repomatic]\nminimum-release-age = "10 days"\n',
            "10 days",
            id="section-installed",
        ),
    ],
)
def test_init_config_uv_exclude_newer_follows_minimum_release_age(
    toml_file, uv_table, repomatic_table, expected
) -> None:
    """`[tool.uv] exclude-newer` takes the window of `minimum-release-age`.

    The workflow `env:` blocks render that window verbatim, and uv compares it
    with the span of `uv.lock` literally: `7 days` against the template's
    `1 week` makes every unfrozen `uv` command in CI resolve the lockfile again.
    """
    content = (
        f'[project]\nname = "papaya"\nversion = "1.0.0"\n\n{uv_table}\n'
        f"{repomatic_table}"
    )
    result = init_config("uv", toml_file(content))
    merged = tomlrt.loads(content if result is None else result)
    assert merged["tool"]["uv"]["exclude-newer"] == expected


def test_full_ruff_init(toml_file) -> None:
    """Verify full ruff config initialization."""
    result = init_config(
        "ruff",
        toml_file(BARE_PYPROJECT),
    )
    assert result is not None
    parsed = tomlrt.loads(result)

    assert "tool" in parsed
    assert "ruff" in parsed["tool"]
    assert parsed["tool"]["ruff"].get("preview") is True
    assert "lint" in parsed["tool"]["ruff"]
    assert "format" in parsed["tool"]["ruff"]


def test_adds_config_to_empty_pyproject(toml_file) -> None:
    """Verify that config is added to a pyproject.toml without the section."""
    path = toml_file(BARE_PYPROJECT)

    try:
        result = init_config("ruff", path)
        assert result is not None
        assert "[tool.ruff]" in result
        assert "preview = true" in result
        # Verify dotted keys are preserved (ruff.toml uses dotted keys, not
        # sections).
        assert "lint.ignore" in result
        assert "format.docstring-code-format" in result
    finally:
        path.unlink()


def test_adds_bumpversion_with_array_sections(toml_file) -> None:
    """Verify that bumpversion [[files]] sections are transformed."""
    path = toml_file(BARE_PYPROJECT)

    try:
        result = init_config("bumpversion", path)
        assert result is not None
        assert "[tool.bumpversion]" in result
        assert "[[tool.bumpversion.files]]" in result
    finally:
        path.unlink()


def test_returns_none_if_section_exists(toml_file) -> None:
    """Verify that None is returned if the section already exists."""
    path = toml_file(
        '[project]\nname = "test"\nversion = "0.1.0"\n\n[tool.ruff]\npreview = false\n'
    )

    try:
        result = init_config("ruff", path)
        assert result is None
    finally:
        path.unlink()


def test_preserves_existing_content(toml_file) -> None:
    """Verify that existing content is preserved when adding config."""
    original = '[project]\nname = "test"\nversion = "1.0.0"\n'
    path = toml_file(original)
    result = init_config("ty", path)
    assert result is not None
    assert 'name = "test"' in result
    assert 'version = "1.0.0"' in result
    assert "[tool.ty]" in result


@pytest.mark.parametrize(
    ("tables", "config_type", "expected"),
    (
        pytest.param(
            ("uv", "ruff", "typos", "pytest", "coverage", "lychee", "orchard"),
            "ty",
            ("uv", "ruff", "typos", "ty", "pytest", "coverage", "lychee", "orchard"),
            id="between-ranked-tables",
        ),
        pytest.param(("ruff", "pytest"), "uv", ("uv", "ruff", "pytest"), id="first"),
        pytest.param(
            ("ruff", "orchard"),
            "bumpversion",
            ("ruff", "bumpversion", "orchard"),
            id="before-an-unranked-table",
        ),
        pytest.param(
            ("ruff", "orchard"),
            "mdformat",
            ("ruff", "orchard", "mdformat"),
            id="unranked-stays-last",
        ),
    ),
)
def test_merge_tool_config_inserts_where_pyproject_fmt_sorts(
    tables: tuple[str, ...], config_type: str, expected: tuple[str, ...]
) -> None:
    """A missing section lands where `pyproject-fmt` sorts it, and nothing else moves.

    `pyproject-fmt` ranks the tables of
    {data}`~repomatic.init.tool_config.PYPROJECT_FMT_TOOL_ORDER` and writes every
    other table after them. A section appended at the end costs one more
    `format-pyproject` pull request per seed. Taking the seeded section back
    out must give the original text, so no other table moved.
    """
    content = BARE_PYPROJECT + "".join(
        f'\n[tool.{name}]\nfruit = "apple"\n' for name in tables
    )
    comp = TOOL_CONFIG_COMPONENTS[config_type]

    merged = merge_tool_config(content, comp)

    assert merged is not None
    doc = tomlrt.loads(merged)
    assert tuple(doc["tool"]) == expected
    del doc["tool"][comp.tool_name]
    assert tomlrt.dumps(doc) == content


def test_unknown_config_type_raises_error() -> None:
    """Verify that an unknown config type raises ValueError."""
    with pytest.raises(ValueError, match="Unknown config type"):
        init_config("nonexistent", Path("pyproject.toml"))


# --- Init orchestration tests ---


def test_default_version_pin():
    """Verify version pin is derived correctly."""
    pin = default_version_pin()
    assert pin.startswith("v")
    # Should not contain .dev suffix.
    assert ".dev" not in pin


# --- Cooldown-gated default pin ---

# Three releases: 7.4.0 and 7.4.1 sit outside an 8-day window on 2026-08-02
# (cutoff 2026-07-25), 7.4.2 is inside it.
_COOLDOWN_CANDIDATES = [
    Candidate("7.4.0", "2026-07-01", "v7.4.0"),
    Candidate("7.4.1", "2026-07-24", "v7.4.1"),
    Candidate("7.4.2", "2026-07-31", "v7.4.2"),
]

# The same three releases, dated so the verdict holds whatever the real clock
# says: 7.4.1 is always aged, 7.4.2 always fresh. Required by any test driving
# `run_init`, which owns the cooldown comparison internally and exposes no
# `today` hook to freeze, unlike `resolve_default_pin`.
_CLOCK_ROBUST_CANDIDATES = [
    Candidate("7.4.1", "2020-01-01", "v7.4.1"),
    Candidate("7.4.2", "2999-01-01", "v7.4.2"),
]


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        # The running version has cleared the window: pin it unchanged. This is
        # the CI sync-repomatic path (init runs at the already-pinned, aged
        # version), which must stay an idempotent no-op.
        pytest.param("7.4.1", None, id="aged-base-pins-itself"),
        # A --refresh landed on a version still inside the window: step back to
        # the newest release that has cleared it.
        pytest.param("7.4.2", "7.4.1", id="fresh-base-steps-back"),
        # The running version is not published (yet): fail open to it.
        pytest.param("9.9.9", None, id="absent-base-fails-open"),
    ],
)
def test_select_cooldown_pin(base, expected):
    result = _select_cooldown_pin(
        _COOLDOWN_CANDIDATES, base, timedelta(days=8), date(2026, 8, 2)
    )
    assert (result.version if result else None) == expected


def test_select_cooldown_pin_no_aged_predecessor():
    """A fresh base with no cleared predecessor has nothing to step back to."""
    candidates = [Candidate("7.4.2", "2026-07-31", "v7.4.2")]
    result = _select_cooldown_pin(
        candidates, "7.4.2", timedelta(days=8), date(2026, 8, 2)
    )
    assert result is None


def test_resolve_default_pin_aged_version_is_noop(monkeypatch, pin_build):
    """An aged running version pins itself with its build SHA, no step-back.

    Locks in the CI sync-repomatic invariant: init at the already-pinned version
    never moves the pin and never resolves a replacement SHA.
    """
    pin_build(version="7.4.1", candidates=_COOLDOWN_CANDIDATES)
    monkeypatch.setattr(
        init_upgrade,
        "resolve_tag_to_sha",
        lambda _url, _tag: pytest.fail("aged base must not resolve a new SHA"),
    )
    assert resolve_default_pin(Config(), today=date(2026, 8, 2)) == ("v7.4.1", "a" * 40)


def test_resolve_default_pin_steps_back_when_fresh(pin_build):
    """A fresh running version steps the pin back, re-resolves the SHA, and warns.

    The step-back note is appended to the caller-supplied warnings list so
    `run_init` can surface it in the init summary, not only in the log.
    """
    pin_build(candidates=_COOLDOWN_CANDIDATES, tag_sha="b" * 40)
    warnings: list[str] = []
    result = resolve_default_pin(Config(), today=date(2026, 8, 2), warnings=warnings)
    assert result == ("v7.4.1", "b" * 40)
    assert len(warnings) == 1
    assert "7.4.2" in warnings[0] and "v7.4.1" in warnings[0]


def test_resolve_default_pin_aged_version_leaves_warnings_empty(pin_build):
    """The no-op path appends no warning."""
    pin_build(version="7.4.1", candidates=_COOLDOWN_CANDIDATES)
    warnings: list[str] = []
    resolve_default_pin(Config(), today=date(2026, 8, 2), warnings=warnings)
    assert warnings == []


def test_resolve_default_pin_dev_version_skips_datasource(monkeypatch, pin_build):
    """An unreleased dev cut pins its base version without any network call."""
    pin_build(version="7.4.2.dev0", sha="")
    monkeypatch.setattr(
        init_upgrade,
        "github_candidates",
        lambda _url: pytest.fail("dev version must not hit the datasource"),
    )
    assert resolve_default_pin(Config(), today=date(2026, 8, 2)) == ("v7.4.2", None)


def test_resolve_default_pin_zero_window_skips_datasource(monkeypatch, pin_build):
    """A disabled cooldown (0 days) pins the running version without a lookup."""
    pin_build(sha="")
    monkeypatch.setattr(
        init_upgrade,
        "github_candidates",
        lambda _url: pytest.fail("disabled cooldown must not hit the datasource"),
    )
    config = Config(minimum_release_age="0 days")
    assert resolve_default_pin(config, today=date(2026, 8, 2)) == ("v7.4.2", None)


def test_resolve_default_pin_fails_open_when_datasource_empty(monkeypatch, pin_build):
    """An unreachable datasource falls back to the running version."""
    pin_build()
    monkeypatch.setattr(init_upgrade, "github_candidates", lambda _url: [])
    assert resolve_default_pin(Config(), today=date(2026, 8, 2)) == ("v7.4.2", "a" * 40)


def _write_caller(path: Path, version: str, sha: str | None = None) -> None:
    """Drop a minimal upstream thin-caller `uses:` ref at *path*."""
    ref = f"{sha} # v{version}" if sha else f"v{version}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"jobs:\n"
        f"  lint:\n"
        f"    uses: kdeldycke/repomatic/.github/workflows/lint.yaml@{ref}\n",
        encoding="UTF-8",
    )


def test_highest_upstream_pin_none_without_refs(tmp_path):
    """A repository carrying no upstream ref has no floor."""
    assert (
        highest_upstream_pin(
            github_yaml_texts(tmp_path).values(), "kdeldycke/repomatic"
        )
        is None
    )


def test_highest_upstream_pin_converges_stragglers(tmp_path):
    """The repository-wide maximum wins, so a lagging file cannot drag the pin down."""
    workflows = tmp_path / ".github" / "workflows"
    _write_caller(workflows / "lint.yaml", "7.4.2", "a" * 40)
    _write_caller(workflows / "docs.yaml", "7.0.0", "b" * 40)
    assert highest_upstream_pin(
        github_yaml_texts(tmp_path).values(), "kdeldycke/repomatic"
    ) == UpstreamRefPin("7.4.2", "a" * 40)


def test_highest_upstream_pin_prefers_a_hardened_ref(tmp_path):
    """At equal versions the SHA-pinned ref wins, so the floor never unpins one."""
    workflows = tmp_path / ".github" / "workflows"
    _write_caller(workflows / "autolock.yaml", "7.4.2")
    _write_caller(workflows / "lint.yaml", "7.4.2", "a" * 40)
    assert highest_upstream_pin(
        github_yaml_texts(tmp_path).values(), "kdeldycke/repomatic"
    ) == UpstreamRefPin("7.4.2", "a" * 40)


def test_highest_upstream_pin_reads_composite_actions(tmp_path):
    """Composite-action refs count too: `release.yaml` pins one alongside the lanes."""
    action = tmp_path / ".github" / "actions" / "publish-pypi" / "action.yaml"
    _write_caller(action, "7.4.2", "a" * 40)
    assert highest_upstream_pin(
        github_yaml_texts(tmp_path).values(), "kdeldycke/repomatic"
    ) == UpstreamRefPin("7.4.2", "a" * 40)


# The pin `init` resolves across the whole downstream lifecycle. `7.4.2` is
# inside the cooldown window on the reference date, `7.4.1` and `7.4.0` have
# cleared it, and the running build carries SHA `a…`.
@pytest.mark.parametrize(
    ("label", "base", "floor", "expected"),
    [
        (
            "bootstrap on an aged release pins it",
            "7.4.1",
            None,
            ("v7.4.1", "a" * 40),
        ),
        (
            "bootstrap on a fresh release steps back",
            "7.4.2",
            None,
            ("v7.4.1", "b" * 40),
        ),
        (
            "steady state on an aged pin is a no-op",
            "7.4.1",
            UpstreamRefPin("7.4.1", "c" * 40),
            ("v7.4.1", "a" * 40),
        ),
        (
            "steady state on a fresh pin is a no-op too",
            "7.4.2",
            UpstreamRefPin("7.4.2", "c" * 40),
            ("v7.4.2", "a" * 40),
        ),
        (
            "adopting an aged release moves the pin up",
            "7.4.1",
            UpstreamRefPin("7.4.0", "c" * 40),
            ("v7.4.1", "a" * 40),
        ),
        (
            "adopting a fresh release holds at the floor",
            "7.4.2",
            UpstreamRefPin("7.4.1", "c" * 40),
            ("v7.4.1", "c" * 40),
        ),
        (
            "adopting a fresh release still clears a lower floor",
            "7.4.2",
            UpstreamRefPin("7.4.0", "c" * 40),
            ("v7.4.1", "b" * 40),
        ),
        (
            "a deliberate rollback is honored",
            "7.4.0",
            UpstreamRefPin("7.4.2", "c" * 40),
            ("v7.4.0", "a" * 40),
        ),
    ],
)
def test_resolve_default_pin_lifecycle(label, base, floor, expected, monkeypatch):
    """The cooldown gates an adoption and never regresses a committed pin.

    The steady-state rows are the ones that matter in CI: `sync-repomatic` runs
    `init` at the pinned version on every push, so a cooldown verdict recomputed
    there would downgrade the repository for a full window after each bump.
    """
    monkeypatch.setattr(init_upgrade, "__version__", base)
    monkeypatch.setattr(init_upgrade, "__git_tag_sha__", "a" * 40)
    monkeypatch.setattr(
        init_upgrade, "github_candidates", lambda _url: _COOLDOWN_CANDIDATES
    )
    monkeypatch.setattr(
        init_upgrade,
        "resolve_tag_to_sha",
        lambda _url, tag: "b" * 40 if tag == "v7.4.1" else None,
    )
    result = resolve_default_pin(Config(), today=date(2026, 8, 2), floor=floor)
    assert result == expected, label


def test_resolve_default_pin_matching_floor_skips_datasource(monkeypatch, pin_build):
    """A pin equal to the running version is answered without a network call.

    Every CI `sync-repomatic` run takes this path, so it must not depend on the
    GitHub releases datasource being reachable.
    """
    pin_build()
    monkeypatch.setattr(
        init_upgrade,
        "github_candidates",
        lambda _url: pytest.fail("a pin equal to the running version needs no lookup"),
    )
    warnings: list[str] = []
    result = resolve_default_pin(
        Config(),
        today=date(2026, 8, 2),
        warnings=warnings,
        floor=UpstreamRefPin("7.4.2", "c" * 40),
    )
    assert result == ("v7.4.2", "a" * 40)
    assert warnings == []


def test_resolve_default_pin_matching_floor_keeps_on_disk_sha(pin_build):
    """A build with no tag SHA of its own falls back to the pin already on disk.

    Without the fallback, regenerating from a source checkout would rewrite a
    hardened `@<sha> # vX.Y.Z` ref into a bare tag pin, and nothing downstream
    re-hardens an upstream ref.
    """
    pin_build(sha="")
    assert resolve_default_pin(
        Config(),
        today=date(2026, 8, 2),
        floor=UpstreamRefPin("7.4.2", "c" * 40),
    ) == ("v7.4.2", "c" * 40)


def test_resolve_default_pin_held_at_floor_warns(pin_build):
    """Declining to adopt a fresh release is reported, naming the kept version."""
    pin_build(candidates=_COOLDOWN_CANDIDATES)
    warnings: list[str] = []
    resolve_default_pin(
        Config(),
        today=date(2026, 8, 2),
        warnings=warnings,
        floor=UpstreamRefPin("7.4.1", "c" * 40),
    )
    assert len(warnings) == 1
    assert "7.4.2" in warnings[0] and "v7.4.1" in warnings[0]


def test_resolve_workflow_pin_names_the_floor_it_keeps(pin_build):
    """A release cleared above the floor is named, never claimed as the pin.

    `init` carries the content of the running release alone, so it cannot write
    the cleared release in between: every file stays at the floor.
    """
    pin_build(candidates=_CLOCK_ROBUST_CANDIDATES, tag_sha="b" * 40)
    warnings: list[str] = []
    pin = resolve_workflow_pin(
        Config(),
        version=None,
        cooldown=True,
        repo="kdeldycke/repomatic",
        floor=UpstreamRefPin("7.4.0", "c" * 40),
        warnings=warnings,
    )
    assert not pin.adopts_content
    assert not any("pinning" in warning for warning in warnings)
    assert any("v7.4.1" in warning and "--upgrade" in warning for warning in warnings)
    assert any("managed files at v7.4.0" in warning for warning in warnings)


def test_run_init_held_at_floor_leaves_workflows_untouched(tmp_path, pin_build):
    """Declining the pin declines the caller content with it.

    `init` renders workflow bodies from the running wheel and substitutes only
    the `uses:` ref, so regenerating them under a held-back pin ships the new
    release's triggers, `concurrency` groups and `env:` against the old
    release's reusable-workflow surface. Half an adoption is worse than none:
    the caller half lands with nothing pinned to serve it.
    """
    pin_build(version="7.4.1", sha="c" * 40)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)

    # Running version moves inside the cooldown window; the repo stays at 7.4.1.
    pin_build(version="7.4.2", candidates=_CLOCK_ROBUST_CANDIDATES)
    result = run_init_here(tmp_path, components=("workflows",))

    touched = [path for path in result.created + result.updated if "workflows/" in path]
    assert not touched, f"held-back pin still rewrote {touched}"
    autofix = (tmp_path / ".github" / "workflows" / "autofix.yaml").read_text(
        encoding="UTF-8"
    )
    assert f"autofix.yaml@{'c' * 40} # v7.4.1" in autofix
    assert any("Leaving the managed files" in warning for warning in result.warnings)


def test_run_init_held_at_floor_leaves_every_component_untouched(
    tmp_path, monkeypatch, pin_build
):
    """Declining the pin declines the skills, subagents and tool configs too.

    They carry the running release's content as much as a workflow body does,
    and `sync-repomatic` writes the pinned release's copy of each. Written from
    a release the cooldown declines, they come back as a sync pull request that
    reverts them.
    """
    pyproject = write_project(tmp_path, monkeypatch)
    components = ("workflows", "skills", "subagents", "typos")
    pin_build(version="7.4.1", sha="c" * 40)
    run_init_here(tmp_path, components=components, cooldown=False)

    # Stand in for the text of the pinned release, which the running one differs
    # from.
    skill = tmp_path / ".claude" / "skills" / "babysit-ci" / "SKILL.md"
    skill.write_text("Text of the pinned release.\n", encoding="UTF-8")
    seeded = pyproject.read_text(encoding="UTF-8")
    assert seeded.count("ignore-hidden = false") == 1
    pyproject.write_text(
        seeded.replace("ignore-hidden = false", "ignore-hidden = true"),
        encoding="UTF-8",
    )
    before = pyproject.read_bytes()

    pin_build(version="7.4.2", candidates=_CLOCK_ROBUST_CANDIDATES)
    result = run_init_here(tmp_path, components=components)

    assert not result.created
    assert not result.updated
    assert skill.read_text(encoding="UTF-8") == "Text of the pinned release.\n"
    assert pyproject.read_bytes() == before


def test_run_init_first_adoption_writes_workflows_despite_step_back(
    tmp_path, pin_build
):
    """A repository with no pin yet still gets workflows when the cooldown bites.

    The counterpart carve-out: holding the content back needs somewhere to
    stand, and a first-time adoption has no prior tree to keep. Skipping here
    would leave the repository with no workflows at all, so the pin/content
    skew stands as the lesser outcome.
    """
    pin_build(candidates=_CLOCK_ROBUST_CANDIDATES, tag_sha="b" * 40)
    result = run_init_here(tmp_path, components=("workflows",))

    assert any("workflows/" in path for path in result.created)
    autofix = (tmp_path / ".github" / "workflows" / "autofix.yaml").read_text(
        encoding="UTF-8"
    )
    assert f"autofix.yaml@{'b' * 40} # v7.4.1" in autofix


def test_run_init_keeps_a_fresh_pin_already_on_disk(tmp_path, monkeypatch, pin_build):
    """Re-running `init` at the pinned version regenerates without downgrading.

    End-to-end shape of the CI lifecycle: a maintainer adopts a release on its
    publication day, then `sync-repomatic` re-runs `init` at that very version
    on every push. The pin must survive untouched.
    """
    pin_build()
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    monkeypatch.setattr(
        init_upgrade,
        "github_candidates",
        lambda _url: pytest.fail("a pin equal to the running version needs no lookup"),
    )
    run_init_here(tmp_path, components=("workflows",))
    autofix = (tmp_path / ".github" / "workflows" / "autofix.yaml").read_text(
        encoding="UTF-8"
    )
    assert f"autofix.yaml@{'a' * 40} # v7.4.2" in autofix


def test_run_init_records_the_pin_move(tmp_path, pin_build):
    """The result carries both halves of a pin move, and only a forward move.

    A first adoption has no previous release, a regeneration at the pinned
    version moves nothing, and a rollback is deliberate: none of the three is
    an upgrade to review, which is what the closing hint keys on.
    """
    pin_build(version="7.4.1", sha="c" * 40)
    first = run_init_here(tmp_path, components=("workflows",), cooldown=False)
    assert first.previous_pin is None
    assert first.adopted_pin == "7.4.1"
    assert first.upgraded_pin() is None

    pin_build(version="7.4.2", sha="a" * 40)
    upgrade = run_init_here(tmp_path, components=("workflows",), cooldown=False)
    assert upgrade.upgraded_pin() == ("7.4.1", "7.4.2")

    rerun = run_init_here(tmp_path, components=("workflows",), cooldown=False)
    assert rerun.previous_pin == "7.4.2"
    assert rerun.upgraded_pin() is None

    rollback = run_init_here(tmp_path, components=("workflows",), version="v7.4.1")
    assert rollback.adopted_pin == "7.4.1"
    assert rollback.upgraded_pin() is None


def test_run_init_reads_no_pin_without_a_workflow(tmp_path, pin_build):
    """A config-only run neither reads nor writes an upstream pin."""
    pin_build()
    result = run_init_here(tmp_path, components=("skills",))
    assert result.previous_pin is None
    assert result.adopted_pin is None
    assert result.upgraded_pin() is None


def test_init_cli_prints_the_upgrade_launcher(tmp_path, pin_build):
    """A moved pin ends the run with the command launching the upgrade review.

    The launcher names both versions so the skill needs no discovery, and the
    audit follows it because the two answer different questions: what the
    release offers, then what the repository drifted from.
    """
    pin_build(version="7.4.1", sha="c" * 40)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)

    pin_build(version="7.4.2", sha="a" * 40)
    cli_result = CliRunner().invoke(
        repomatic,
        ["init", "workflows", "--no-cooldown", "--output-dir", str(tmp_path)],
    )

    assert cli_result.exit_code == 0, cli_result.output
    assert "Apply what repomatic v7.4.1 to v7.4.2 lets" in cli_result.output
    assert "claude --model opus '/repomatic-upgrade v7.4.1 v7.4.2'" in cli_result.output
    # The skill is not on disk in a fresh tree, and the hint says so.
    assert 'run "repomatic init skills/repomatic-upgrade" first' in cli_result.output


def test_init_cli_skips_the_install_hint_once_the_skill_is_on_disk(tmp_path, pin_build):
    """The install line is for repositories that never installed the skill."""
    pin_build(version="7.4.1", sha="c" * 40)
    run_init_here(
        tmp_path, components=("workflows", "skills/repomatic-upgrade"), cooldown=False
    )

    pin_build(version="7.4.2", sha="a" * 40)
    cli_result = CliRunner().invoke(
        repomatic,
        ["init", "workflows", "--no-cooldown", "--output-dir", str(tmp_path)],
    )

    assert cli_result.exit_code == 0, cli_result.output
    assert "claude --model opus '/repomatic-upgrade v7.4.1 v7.4.2'" in cli_result.output
    assert "not installed here" not in cli_result.output


def test_init_cli_prints_no_launcher_without_a_pin_move(tmp_path, pin_build):
    """A first adoption has no previous release to review against."""
    pin_build(version="7.4.2", sha="a" * 40)
    cli_result = CliRunner().invoke(
        repomatic,
        ["init", "workflows", "--no-cooldown", "--output-dir", str(tmp_path)],
    )
    assert cli_result.exit_code == 0, cli_result.output
    assert "/repomatic-upgrade" not in cli_result.output


def test_init_cli_names_the_tool_pins_still_inside_the_cooldown(
    tmp_path, monkeypatch, pin_build
):
    """A moved pin first lists the failures of the registry pin cooldown check.

    The new release can pin a tool before that tool clears the window, and each
    job installing it then fails. The entry that admits it belongs in the commit
    that moves the pin, so the step comes before that commit. The check reads
    the `[tool.uv]` section of the target repository, where an entry already
    admits its pin.
    """
    pin_build(version="7.4.1", sha="c" * 40)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.uv]\nexclude-newer-package = { cherry = "2026-10-31T00:00:00Z" }\n',
        encoding="UTF-8",
    )
    tool_tables = []

    def check(ctx):
        tool_tables.append(ctx.tool_table)
        return [
            CheckResult(False, "`repomatic run papaya` cannot install 1.2.3 yet."),
            CheckResult(True, "cherry 4.5.6 is admitted by its entry."),
            CheckResult(None, "Registry pin cooldown: skipped for kiwi."),
        ]

    monkeypatch.setattr(init_run, "check_registry_pin_cooldown", check)

    pin_build(version="7.4.2", sha="a" * 40)
    cli_result = CliRunner().invoke(
        repomatic,
        ["init", "workflows", "--no-cooldown", "--output-dir", str(tmp_path)],
    )

    assert cli_result.exit_code == 0, cli_result.output
    assert tool_tables == [
        {"uv": {"exclude-newer-package": {"cherry": "2026-10-31T00:00:00Z"}}}
    ]
    steps = cli_result.output.split("Next steps:", 1)[1]
    assert "1. Each job that installs one of these tool pins fails" in steps
    assert "     `repomatic run papaya` cannot install 1.2.3 yet." in steps
    assert steps.index("papaya") < steps.index("/repomatic-upgrade")
    assert "Commit the generated files" not in steps
    assert "admitted by its entry" not in cli_result.output
    assert "skipped for kiwi" not in cli_result.output


@pytest.mark.parametrize(
    ("pyproject", "config", "nuitka_active"),
    (
        pytest.param(
            '[project.scripts]\npapaya = "papaya.cli:main"\n',
            Config(),
            True,
            id="console-script",
        ),
        pytest.param('[project]\nname = "papaya"\n', Config(), False, id="no-script"),
        pytest.param(
            '[project.scripts]\npapaya = "papaya.cli:main"\n',
            Config(nuitka_enabled=False),
            False,
            id="nuitka-disabled",
        ),
    ),
)
def test_tool_pins_in_cooldown_reads_the_binary_build_of_the_target(
    tmp_path, monkeypatch, pyproject, config, nuitka_active
):
    """The check reads whether the target repository compiles binaries.

    That answer comes from the console scripts of the target repository, not
    from those of the current directory, which `--output-dir` can tell apart.
    """
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="UTF-8")
    seen = []

    def check(ctx):
        seen.append(ctx.nuitka_active)
        return []

    monkeypatch.setattr(init_run, "check_registry_pin_cooldown", check)
    assert init_run._tool_pins_in_cooldown(tmp_path, config) == []
    assert seen == [nuitka_active]


def test_run_init_checks_no_tool_pin_without_a_pin_move(
    tmp_path, monkeypatch, pin_build
):
    """A first adoption and a regeneration bring no new tool pin to check."""
    monkeypatch.setattr(
        init_run,
        "check_registry_pin_cooldown",
        lambda _ctx: pytest.fail("only a moved pin brings new tool pins"),
    )
    pin_build(version="7.4.2", sha="a" * 40)
    first = run_init_here(tmp_path, components=("workflows",), cooldown=False)
    rerun = run_init_here(tmp_path, components=("workflows",), cooldown=False)
    assert first.tool_pins_in_cooldown == rerun.tool_pins_in_cooldown == []


def test_next_steps_skip_a_run_that_staged_only_ephemeral_files():
    """Labels staged for `labelmaker` leave nothing to commit."""
    result = InitResult(created=sorted(EPHEMERAL_TARGETS))
    assert result.next_steps(Path("papaya"), Config()) == []


def test_next_steps_mention_the_setup_issues_after_a_workflow_write():
    """A written workflow adds the step about the setup issues."""
    result = InitResult(created=[".github/workflows/lint.yaml"])

    steps = result.next_steps(Path("papaya"), Config())

    assert steps[0] == "Commit the generated files and push."
    assert "open issues" in steps[1]
    assert len(steps) == 2


def test_next_steps_hand_a_pin_move_to_the_review():
    """A moved pin ends on the review, which commits: no step pushes before it.

    A push ahead of the review would publish the copies whose local edits the
    run overwrote, and the repository pushed its first workflows long ago.
    """
    result = InitResult(
        updated=[".github/workflows/lint.yaml"],
        previous_pin="7.4.1",
        adopted_pin="7.4.2",
    )

    steps = result.next_steps(Path("papaya"), Config())

    assert len(steps) == 1
    assert "claude --model opus '/repomatic-upgrade v7.4.1 v7.4.2'" in steps[0]
    assert "commits the upgrade, then its own changes, and pushes nothing" in steps[0]


def test_next_steps_skip_the_setup_issues_on_a_regeneration():
    """A repository already pinning a release pushed its workflows before."""
    result = InitResult(
        updated=[".github/workflows/lint.yaml"],
        previous_pin="7.4.2",
        adopted_pin="7.4.2",
    )

    assert result.next_steps(Path("papaya"), Config()) == [
        "Commit the generated files and push."
    ]


# --- Upgrade record ---


@pytest.fixture
def git_tree(tmp_path: Path, hermetic_git) -> Path:
    """A git work tree at *tmp_path*, holding one commit."""
    run_git("init", "--initial-branch=main", cwd=tmp_path)
    seed_commit(tmp_path, "readme.md", "Papaya orchard.\n", "Plant the orchard")
    return tmp_path


def test_init_records_a_pin_move_in_the_git_directory(git_tree, pin_build):
    """The record lists what the run wrote, and the commit and tree it found."""
    pin_build(version="7.4.1", sha="c" * 40)
    run_init_here(git_tree, components=("workflows",), cooldown=False)
    run_git("add", "--all", cwd=git_tree)
    run_git(
        "-c",
        "user.name=Seeder",
        "-c",
        "user.email=seeder@example.com",
        "commit",
        "--message",
        "Adopt the workflows",
        cwd=git_tree,
    )
    head = run_git("rev-parse", "HEAD", cwd=git_tree).strip()
    (git_tree / "notes.md").write_text("Kiwi harvest.\n", encoding="UTF-8")

    pin_build(version="7.4.2", sha="a" * 40)
    cli_result = CliRunner().invoke(
        repomatic,
        ["init", "workflows", "--no-cooldown", "--output-dir", str(git_tree)],
    )

    assert cli_result.exit_code == 0, cli_result.output
    record_path = git_tree / ".git" / UPGRADE_RECORD
    record = json.loads(record_path.read_text(encoding="UTF-8"))
    assert (record["previous_pin"], record["adopted_pin"]) == ("7.4.1", "7.4.2")
    assert record["head"] == head
    assert record["modified_before"] == ["notes.md"]
    assert ".github/workflows/lint.yaml" in record["updated"]
    assert record["deleted"] == []
    # Git never tracks the record, so a commit of the upgrade cannot take it.
    status = run_git("status", "--porcelain", "--untracked-files=all", cwd=git_tree)
    assert UPGRADE_RECORD not in status


def test_init_records_no_first_adoption(git_tree, pin_build):
    """A first adoption moves no pin, so it reads no tree and leaves no record."""
    pin_build(version="7.4.2", sha="a" * 40)

    result = run_init_here(git_tree, components=("workflows",), cooldown=False)

    assert result.head is None
    assert result.write_record(git_tree, DeletionPolicy()) is None
    assert not (git_tree / ".git" / "repomatic").exists()


def test_init_records_nothing_outside_a_git_work_tree(tmp_path, pin_build):
    """A pin move in a directory git does not track has nowhere to record."""
    pin_build(version="7.4.1", sha="c" * 40)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    pin_build(version="7.4.2", sha="a" * 40)

    result = run_init_here(tmp_path, components=("workflows",), cooldown=False)

    assert result.upgraded_pin() == ("7.4.1", "7.4.2")
    assert result.head is None
    assert result.write_record(tmp_path, DeletionPolicy()) is None


def test_upgrade_skill_reads_the_record_init_writes():
    """The context of the upgrade skill prints the file `write_record` writes."""
    entry = COMPONENTS_BY_NAME["skills"].entry(UPGRADE_SKILL)
    assert entry is not None
    body = get_data_content(f"{entry.source}/{SKILL_FILENAME}")
    assert f"!`cat .git/{UPGRADE_RECORD} " in body


UPGRADE_SKILL_RECORD_KEYS = (
    "adopted_pin",
    "created",
    "deleted",
    "head",
    "modified_before",
    "overwritten_edits",
    "previous_pin",
    "removed_review",
    "updated",
    "warnings",
)
"""The keys of the upgrade record that the `repomatic-upgrade` skill reads."""


@pytest.mark.parametrize("key", UPGRADE_SKILL_RECORD_KEYS)
def test_upgrade_skill_and_record_agree_on_each_key(key, git_tree):
    """Each record key the upgrade skill reads is one `write_record` writes.

    A rename on either side fails here, before the skill reads a key that the
    record no longer holds.
    """
    entry = COMPONENTS_BY_NAME["skills"].entry(UPGRADE_SKILL)
    assert entry is not None
    body = get_data_content(f"{entry.source}/{SKILL_FILENAME}")
    assert f"`{key}`" in body, f"The {UPGRADE_SKILL} skill names no `{key}`."

    result = InitResult(previous_pin="7.4.1", adopted_pin="7.4.2")
    target = result.write_record(git_tree, DeletionPolicy())
    assert target is not None
    record = json.loads(target.read_text(encoding="UTF-8"))
    assert key in record, f"The upgrade record holds no `{key}`."


def test_run_init_no_cooldown_skips_datasource(tmp_path, monkeypatch, pin_build):
    """--no-cooldown pins the running version and never consults the datasource."""
    pin_build(sha="")
    monkeypatch.setattr(
        init_upgrade,
        "github_candidates",
        lambda _url: pytest.fail("cooldown=False must not hit the datasource"),
    )
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    autofix = (tmp_path / ".github" / "workflows" / "autofix.yaml").read_text(
        encoding="UTF-8"
    )
    assert "kdeldycke/repomatic/.github/workflows/autofix.yaml@v7.4.2" in autofix


# --- `init --upgrade` ---

# PyPI releases dated against 2026-09-18 and a one-week window (cutoff
# 2026-09-11): 7.15.0 is the newest cleared release, 7.16.0 is still inside the
# window, and the 8.0.0rc1 pre-release never counts.
_UPGRADE_CANDIDATES = [
    Candidate("7.11.0", "2026-08-13", "7.11.0"),
    Candidate("7.15.0", "2026-09-07", "7.15.0"),
    Candidate("7.16.0", "2026-09-15", "7.16.0"),
    Candidate("8.0.0rc1", "2026-08-01", "8.0.0rc1"),
]

_UPGRADE_TODAY = date(2026, 9, 18)

# The same releases, dated so the verdict holds whatever the real clock says,
# for the tests driving the CLI, which exposes no `today` hook.
_CLOCK_ROBUST_UPGRADE_CANDIDATES = [
    Candidate("7.11.0", "2020-01-01", "7.11.0"),
    Candidate("7.15.0", "2020-06-01", "7.15.0"),
    Candidate("7.16.0", "2999-01-01", "7.16.0"),
]

_UPGRADE_NOTES = {
    "repomatic": (
        "https://github.com/kdeldycke/repomatic",
        [
            (
                "v7.13.0",
                (
                    "- **Breaking:** the `mango` key is renamed `papaya`.\n"
                    "- New `kiwi` command."
                ),
            ),
            (
                "v7.15.0",
                (
                    "- **Deprecated:** the `lime` alias, removed in `8.0.0`.\n"
                    "- Faster `banana` sorting."
                ),
            ),
        ],
    )
}


@pytest.mark.parametrize(
    ("floor", "version", "released", "previous", "held_back"),
    [
        # The usual CI run: the pin sits behind the newest cleared release.
        pytest.param(
            "7.11.0", "7.15.0", "2026-09-07", "7.11.0", "7.16.0", id="pin-behind"
        ),
        # Already on the newest cleared release: regenerate at the pin.
        pytest.param(
            "7.15.0", "7.15.0", "2026-09-07", "7.15.0", "7.16.0", id="pin-current"
        ),
        # A release pinned by hand inside the window is never moved back.
        pytest.param("7.16.0", "7.16.0", "2026-09-15", "7.16.0", None, id="pin-ahead"),
        # A first adoption takes the newest cleared release.
        pytest.param(None, "7.15.0", "2026-09-07", None, "7.16.0", id="no-pin"),
    ],
)
def test_resolve_upgrade_target(
    tmp_path, monkeypatch, pin_build, floor, version, released, previous, held_back
):
    pin_build(version="7.11.0")
    monkeypatch.setattr(
        init_upgrade, "pypi_candidates", lambda _package: _UPGRADE_CANDIDATES
    )
    if floor:
        _write_caller(tmp_path / ".github" / "workflows" / "lint.yaml", floor, "c" * 40)

    target = resolve_upgrade_target(Config(), tmp_path, today=_UPGRADE_TODAY)

    assert target is not None
    assert target.version == version
    assert target.released == released
    assert target.previous == previous
    assert (target.held_back.version if target.held_back else None) == held_back


@pytest.mark.parametrize(
    "config",
    [
        pytest.param(Config(upstream_pin_sync=False), id="upstream-pin-sync-off"),
        pytest.param(
            Config(workflow=WorkflowConfig(sync=False)), id="workflow-sync-off"
        ),
    ],
)
def test_resolve_upgrade_target_opt_outs(tmp_path, monkeypatch, pin_build, config):
    """Both opt-outs skip the upgrade before any datasource lookup."""
    pin_build(version="7.11.0")
    monkeypatch.setattr(
        init_upgrade, "pypi_candidates", lambda _package: pytest.fail("opted out")
    )
    assert resolve_upgrade_target(config, tmp_path, today=_UPGRADE_TODAY) is None


def test_resolve_upgrade_target_skips_development_builds(
    tmp_path, monkeypatch, pin_build
):
    """A development build has no published release to compare against."""
    pin_build(version="7.16.0.dev0")
    monkeypatch.setattr(
        init_upgrade,
        "pypi_candidates",
        lambda _package: pytest.fail("development build"),
    )
    assert resolve_upgrade_target(Config(), tmp_path, today=_UPGRADE_TODAY) is None


@pytest.mark.parametrize(
    "candidates",
    [
        pytest.param([], id="no-data"),
        pytest.param([Candidate("7.16.0", "2026-09-15", "7.16.0")], id="all-fresh"),
    ],
)
def test_resolve_upgrade_target_without_a_cleared_release(
    tmp_path, monkeypatch, pin_build, candidates
):
    """No release past the window, or no release data, leaves the pin alone."""
    pin_build(version="7.11.0")
    monkeypatch.setattr(init_upgrade, "pypi_candidates", lambda _package: candidates)
    _write_caller(tmp_path / ".github" / "workflows" / "lint.yaml", "7.11.0")
    assert resolve_upgrade_target(Config(), tmp_path, today=_UPGRADE_TODAY) is None


def test_upgrade_target_in_process(pin_build):
    """Only a target naming the running release skips the hand-off."""
    pin_build(version="7.15.0")
    assert UpgradeTarget("7.15.0", "2026-09-07").in_process
    assert not UpgradeTarget("7.16.0", "2026-09-15").in_process


def test_upgrade_command():
    """The child runs the target with the parent's verdict and the window."""
    command = upgrade_command(
        "7.15.0", ["--output-dir", "/orchard"], config=Config(), today=_UPGRADE_TODAY
    )
    assert command == [
        "uvx",
        "--no-progress",
        "--exclude-newer",
        "2026-09-11",
        "--exclude-newer-package",
        "repomatic=P0D",
        "--from",
        "repomatic==7.15.0",
        "repomatic",
        "init",
        "--no-cooldown",
        "--output-dir",
        "/orchard",
    ]


def test_upgrade_command_without_a_window():
    """A disabled window passes no cutoff, and the exemption keeps the target."""
    command = upgrade_command(
        "7.15.0", [], config=Config(minimum_release_age="0 days"), today=_UPGRADE_TODAY
    )
    assert "--exclude-newer" not in command
    assert command[command.index("--exclude-newer-package") + 1] == "repomatic=P0D"


def test_upgrade_command_exempts_the_package_of_a_renamed_fork():
    """A fork under another name runs with an exemption naming its own package.

    An exemption naming `repomatic` admits nothing the fork installs, so the
    child would wait out the cooldown on the release it was asked to run.
    """
    command = upgrade_command(
        "7.15.0", [], config=Config(), repo="orchard/fig", today=_UPGRADE_TODAY
    )
    assert command[command.index("--exclude-newer-package") + 1] == "fig=P0D"
    assert command[command.index("--from") + 1] == "fig==7.15.0"


def _upgraded_tree(tmp_path: Path, previous: str | None, adopted: str) -> UpgradeTarget:
    """Pin the tree at *adopted* as a finished run would, and return its target."""
    _write_caller(tmp_path / ".github" / "workflows" / "lint.yaml", adopted, "d" * 40)
    return UpgradeTarget(
        adopted,
        "2026-09-07",
        previous=previous,
        held_back=Candidate("7.16.0", "2026-09-15", "7.16.0"),
    )


def test_upgrade_report(tmp_path, monkeypatch):
    """The report reads top-down: the move and its notes, what breaks, the review.

    The output of the run follows the review launcher, under no heading of its own.
    """
    target = _upgraded_tree(tmp_path, "7.11.0", "7.15.0")
    monkeypatch.setattr(
        init_upgrade, "fetch_github_release_notes", lambda _items: _UPGRADE_NOTES
    )
    init_output = (
        "warning: Unknown configuration option(s): mango. Valid options: kiwi, lime\n"
        "warning: Unknown configuration option(s): mango. Valid options: kiwi, lime\n"
        "Updated 6 existing file(s):\n"
    )

    report = upgrade_report(
        target, tmp_path, Config(), init_output=init_output, today=_UPGRADE_TODAY
    )

    assert report is not None
    adopted, body = report
    assert adopted == "7.15.0"
    markers = [
        "## 🆙 Upgraded release",
        "### Release notes",
        "## 💥 Breaking changes and deprecations",
        "## 🧭 Upgrade review",
        "/repomatic-upgrade v7.11.0 v7.15.0",
        "printed these warnings:",
        "<summary>Full output of <code>repomatic init</code>",
        "## ⏸️ Held back by cooldown",
    ]
    assert [body.index(marker) for marker in markers] == sorted(
        body.index(marker) for marker in markers
    )
    assert "## 📋" not in body
    assert "(https://github.com/kdeldycke/repomatic/compare/v7.11.0...v7.15.0)" in body
    assert (
        "- [`v7.13.0`](https://github.com/kdeldycke/repomatic/releases/tag/v7.13.0):"
        " **Breaking:** the `mango` key is renamed `papaya`." in body
    )
    assert (
        "- [`v7.15.0`](https://github.com/kdeldycke/repomatic/releases/tag/v7.15.0):"
        " **Deprecated:** the `lime` alias, removed in `8.0.0`." in body
    )
    # Other bullets stay in the release notes only.
    assert body.count("New `kiwi` command.") == 1
    # The warnings are listed once each, cut after their first sentence, and
    # the full output keeps every line.
    assert "```text\nwarning: Unknown configuration option(s): mango.\n```" in body
    assert body.count("Valid options: kiwi, lime") == 2
    assert "`7.16.0`" in body


@pytest.mark.parametrize(
    ("previous", "adopted"),
    [
        pytest.param("7.15.0", "7.15.0", id="pin-unmoved"),
        pytest.param(None, "7.15.0", id="first-adoption"),
    ],
)
def test_upgrade_report_without_a_move(tmp_path, monkeypatch, previous, adopted):
    """A run that moved no pin forward reports nothing, and fetches nothing."""
    target = _upgraded_tree(tmp_path, previous, adopted)
    monkeypatch.setattr(
        init_upgrade,
        "fetch_github_release_notes",
        lambda _items: pytest.fail("no move"),
    )
    assert upgrade_report(target, tmp_path, Config(), today=_UPGRADE_TODAY) is None


@pytest.mark.parametrize(
    ("output", "builds"),
    (
        pytest.param(None, 0, id="no-output"),
        pytest.param("report.md", 1, id="no-move"),
    ),
)
def test_emit_upgrade_report_writes_nothing(tmp_path, monkeypatch, output, builds):
    """No `--output`, or a run that moved no pin, writes no report.

    Without a destination, the report is not even built.
    """
    target = _upgraded_tree(tmp_path, "7.15.0", "7.15.0")
    monkeypatch.setattr(
        init_upgrade,
        "fetch_github_release_notes",
        lambda _items: pytest.fail("no move"),
    )
    calls = []

    def build(*args, **kwargs):
        calls.append(args)
        return upgrade_report(*args, **kwargs)

    monkeypatch.setattr("repomatic.cli.repo.upgrade_report", build)

    _emit_upgrade_report(
        target,
        Config(),
        repo="fruit/orchard",
        output_dir=tmp_path,
        init_output="",
        output=None if output is None else tmp_path / output,
        output_format="markdown",
    )

    assert len(calls) == builds
    assert not (tmp_path / "report.md").exists()


@pytest.mark.parametrize(
    ("notes", "notes_read"),
    [
        pytest.param(
            {
                "repomatic": (
                    "https://github.com/kdeldycke/repomatic",
                    [("v7.15.0", "- Faster `banana` sorting.")],
                )
            },
            True,
            id="none-listed",
        ),
        pytest.param({}, False, id="notes-unavailable"),
    ],
)
def test_upgrade_report_without_breaking_entries(
    tmp_path, monkeypatch, notes, notes_read
):
    """No entry to list renders no section, whether the notes were read or not.

    The release notes section tells the two cases apart.
    """
    target = _upgraded_tree(tmp_path, "7.11.0", "7.15.0")
    monkeypatch.setattr(
        init_upgrade, "fetch_github_release_notes", lambda _items: notes
    )

    report = upgrade_report(target, tmp_path, Config(), today=_UPGRADE_TODAY)

    assert report is not None
    _adopted, body = report
    assert "Breaking changes" not in body
    assert ("### Release notes" in body) is notes_read


def _upgrade_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the CLI from a project of its own, with release data served locally."""
    (tmp_path / "pyproject.toml").write_text("[tool.repomatic]\n", encoding="UTF-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setattr(
        init_upgrade,
        "pypi_candidates",
        lambda _package: _CLOCK_ROBUST_UPGRADE_CANDIDATES,
    )
    monkeypatch.setattr(
        init_upgrade, "fetch_github_release_notes", lambda _items: _UPGRADE_NOTES
    )


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param(["workflows"], id="components"),
        pytest.param(["--version", "v7.15.0"], id="version"),
    ],
)
def test_init_upgrade_takes_the_whole_tree(extra):
    result = CliRunner().invoke(repomatic, ["init", "--upgrade", *extra])
    assert result.exit_code == 2
    assert "--upgrade moves every managed file to one release" in result.output


def test_init_upgrade_hands_off_to_the_newest_cleared_release(
    tmp_path, monkeypatch, pin_build
):
    """A newer release runs as a child, and the report names both ends."""
    _upgrade_project(tmp_path, monkeypatch)
    pin_build(version="7.11.0", sha="c" * 40)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    commands: list[list[str]] = []

    def child(command, output_dir):
        # Stand in for the target release: regenerate the callers at it.
        commands.append(list(command))
        pin_build(version="7.15.0", sha="d" * 40)
        run_init(
            output_dir=output_dir,
            components=("workflows",),
            cooldown=False,
            config=load_repomatic_config(),
        )
        return subprocess.CompletedProcess(
            command,
            0,
            stdout="warning: Unknown configuration option(s): mango. Valid options:"
            " kiwi\nUpdated 6 existing file(s):\n",
        )

    monkeypatch.setattr(init_upgrade, "run_upgrade", child)
    github_output = tmp_path / "github-output"

    result = CliRunner().invoke(
        repomatic,
        [
            "init",
            "--upgrade",
            "--delete-excluded",
            "--output-dir",
            str(tmp_path),
            "--output",
            str(github_output),
            "--output-format",
            "github-actions",
        ],
    )

    assert result.exit_code == 0, result.output
    command = commands[0]
    assert command[command.index("--from") :] == [
        "--from",
        "repomatic==7.15.0",
        "repomatic",
        "init",
        "--no-cooldown",
        "--upstream-repo",
        "kdeldycke/repomatic",
        "--output-dir",
        str(tmp_path.resolve()),
        "--delete-excluded",
    ]
    # The child's output reaches the log as it came.
    assert "Updated 6 existing file(s):" in result.output
    outputs = dict(
        line.split("=", 1)
        for line in github_output.read_text(encoding="UTF-8").splitlines()
    )
    assert outputs["upgrade_version"] == "7.15.0"
    report = Path(outputs["upgrade_report_file"]).read_text(encoding="UTF-8")
    assert "`7.11.0` → `7.15.0`" in report
    assert "warning: Unknown configuration option(s): mango." in report
    assert "/repomatic-upgrade v7.11.0 v7.15.0" in report


def test_init_upgrade_fails_with_the_child(tmp_path, monkeypatch, pin_build):
    """A failed child fails the command, and no report claims an upgrade."""
    _upgrade_project(tmp_path, monkeypatch)
    pin_build(version="7.11.0", sha="c" * 40)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    monkeypatch.setattr(
        init_upgrade,
        "run_upgrade",
        lambda command, _output_dir: subprocess.CompletedProcess(
            command, 1, stdout="No solution found.\n"
        ),
    )
    github_output = tmp_path / "github-output"

    result = CliRunner().invoke(
        repomatic,
        [
            "init",
            "--upgrade",
            "--output-dir",
            str(tmp_path),
            "--output",
            str(github_output),
        ],
    )

    assert result.exit_code == 1
    assert "repomatic 7.15.0 init exited with code 1." in result.output
    assert not github_output.exists()


def test_init_upgrade_runs_in_process_on_the_target(tmp_path, monkeypatch, pin_build):
    """On the target already: no child, and no second cooldown verdict."""
    _upgrade_project(tmp_path, monkeypatch)
    pin_build(version="7.11.0", sha="c" * 40)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    pin_build(version="7.15.0", sha="d" * 40)
    monkeypatch.setattr(
        init_upgrade, "run_upgrade", lambda *_args: pytest.fail("child")
    )
    monkeypatch.setattr(
        init_upgrade, "github_candidates", lambda _url: pytest.fail("second verdict")
    )
    report_path = tmp_path / "report.md"

    result = CliRunner().invoke(
        repomatic,
        [
            "init",
            "--upgrade",
            "--output-dir",
            str(tmp_path),
            "--output",
            str(report_path),
        ],
    )

    assert result.exit_code == 0, result.output
    autofix = (tmp_path / ".github" / "workflows" / "autofix.yaml").read_text(
        encoding="UTF-8"
    )
    assert f"autofix.yaml@{'d' * 40} # v7.15.0" in autofix
    report = report_path.read_text(encoding="UTF-8")
    assert "`7.11.0` → `7.15.0`" in report
    # Nothing ran as a child, so there is no output to quote.
    assert "Full output of" not in report


_PACKER_JOB = """
  # Pack the recipe archive and hand it to the release engine.
  build-packer:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v5
      - run: echo pack
"""
"""A downstream asset-building job, appended below the managed lanes.

Its `uses:` names no upstream workflow, so `extract_extra_jobs` reads it as a
consumer addition rather than a managed lane.
"""


def _workflow_tree(root: Path) -> dict[str, bytes]:
    """Every generated workflow file under *root*, keyed by relative path."""
    workflows = root / ".github" / "workflows"
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(workflows.rglob("*"))
        if path.is_file()
    }


def _add_downstream_release_job(release: Path) -> None:
    """Append {data}`_PACKER_JOB` to *release* and gate the engine lane on it.

    Rewrites the `release` lane's `needs:` only: `publish-pypi` declares the
    same `needs: build` earlier in the file, so a blind replace would hit it.
    """
    head, marker, tail = release.read_text(encoding="UTF-8").partition("  release:\n")
    gated = tail.replace(
        "    needs: build\n",
        "    needs:\n      - build\n      - build-packer\n",
        1,
    )
    release.write_text(head + marker + gated + _PACKER_JOB, encoding="UTF-8")


def test_run_init_preserves_downstream_release_needs(tmp_path, pin_build):
    """`repomatic init` carries a consumer's own `needs:` edge across a sync.

    Asserted on the entry point `sync-repomatic` actually runs, which is what
    a second renderer once made necessary: two copies of the same logic rendered
    the caller, only one was wired up, and the edge survived in the copy nothing
    called.
    """
    pin_build()
    run_init_here(tmp_path, components=("workflows",), cooldown=False)

    release = tmp_path / ".github" / "workflows" / "release.yaml"
    _add_downstream_release_job(release)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)

    jobs = yaml.safe_load(release.read_text(encoding="UTF-8"))["jobs"]
    assert jobs["release"]["needs"] == ["build", "build-packer"]
    assert "build-packer" in jobs


def test_run_init_is_idempotent(tmp_path, pin_build):
    """A second `init` over its own output rewrites nothing.

    `sync-repomatic` re-runs `init` on every push to `main`, so any non-
    convergent render becomes an unbounded drift that opens a fresh PR forever.
    Checked with downstream extras in the tree, which is where the separator
    between the managed lanes and those extras is re-derived.
    """
    pin_build()
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    _add_downstream_release_job(tmp_path / ".github" / "workflows" / "release.yaml")

    # First re-run absorbs the hand edit; every run after it must be a no-op.
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    settled = _workflow_tree(tmp_path)

    result = run_init_here(tmp_path, components=("workflows",), cooldown=False)
    drifted = sorted(
        name
        for name, content in _workflow_tree(tmp_path).items()
        if settled.get(name) != content
    )
    assert not drifted, f"non-convergent render: {drifted}"
    assert not result.updated


# ---------------------------------------------------------------------------
# Header-only sync of non-reusable workflows
# ---------------------------------------------------------------------------


_DOWNSTREAM_TESTS_YAML = (
    '---\nname: Old Name\n"on":\n  push:\n\njobs:\n\n'
    "  my-tests:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hello\n"
)
"""A downstream `tests.yaml`: canonical header gone stale, own jobs below it."""


def _init_workflow(tmp_path, monkeypatch, filename: str, config=None):
    """Run `init` for a single workflow file and return its content, if written.

    *config* defaults to the configuration of the working directory.
    """
    monkeypatch.setattr(init_upgrade, "__version__", "7.4.2")
    monkeypatch.setattr(init_upgrade, "__git_tag_sha__", "a" * 40)
    run_init(
        output_dir=tmp_path,
        components=(f"workflows/{filename}",),
        cooldown=False,
        config=config or load_repomatic_config(),
    )
    target = tmp_path / ".github" / "workflows" / filename
    return target.read_text(encoding="UTF-8") if target.exists() else None


def test_init_syncs_header_and_keeps_downstream_jobs(tmp_path, monkeypatch):
    """A non-reusable workflow gets the canonical header, keeping its own jobs.

    `tests.yaml` has no `workflow_call` trigger, so it is never rendered as a
    caller: only everything above its `jobs:` line is replaced.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(_DOWNSTREAM_TESTS_YAML, encoding="UTF-8")

    content = _init_workflow(tmp_path, monkeypatch, "tests.yaml")

    assert content is not None
    assert "Old Name" not in content
    assert "concurrency:" in content
    assert "my-tests:" in content
    assert "echo hello" in content


def test_init_exempts_the_package_of_a_renamed_fork(tmp_path, monkeypatch):
    """A fork under another name gets an exemption naming its own package.

    `--upstream-repo` sets the package the inline pin names. An exemption naming
    `repomatic` beside it admits nothing, and the realigned pin cannot resolve
    under the cooldown.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace("echo hello", "uvx 'fig==7.4.1' show-metadata"),
        encoding="UTF-8",
    )
    monkeypatch.setattr(init_upgrade, "__version__", "7.4.2")
    monkeypatch.setattr(init_upgrade, "__git_tag_sha__", "a" * 40)

    run_init(
        output_dir=tmp_path,
        components=("workflows/tests.yaml",),
        cooldown=False,
        config=Config(),
        repo="orchard/fig",
    )

    content = target.read_text(encoding="UTF-8")
    assert "uvx --exclude-newer-package fig=P0D 'fig==7.4.2' show-metadata" in content
    assert "repomatic=P0D" not in content


@pytest.mark.parametrize("filename", ("release.yaml", "tests.yaml"))
def test_init_writes_the_configured_cooldown(tmp_path, monkeypatch, filename):
    """Both generated shapes export the cooldown window of their repository.

    `release.yaml` is rendered whole, and `tests.yaml` gets its header synced.
    Either way the `env:` block lands downstream under a comment saying its
    literal equals `[tool.repomatic] minimum-release-age`.
    """
    target = tmp_path / ".github" / "workflows" / filename
    target.parent.mkdir(parents=True)
    target.write_text(_DOWNSTREAM_TESTS_YAML, encoding="UTF-8")

    content = _init_workflow(
        tmp_path, monkeypatch, filename, Config(minimum_release_age="2 weeks")
    )

    assert content is not None
    assert 'UV_EXCLUDE_NEWER: "2 weeks"' in content
    assert 'UV_EXCLUDE_NEWER: "1 week"' not in content


def test_init_skips_a_non_reusable_workflow_absent_downstream(tmp_path, monkeypatch):
    """Header-only sync never creates a file, it only updates one already there.

    The downstream repo owns the jobs of a non-reusable workflow, so there is
    nothing to write when it has not adopted the workflow at all.
    """
    assert _init_workflow(tmp_path, monkeypatch, "tests.yaml") is None


@pytest.mark.parametrize(
    "pinned",
    (
        # Behind the refs, the lag `check_inline_pins_match_upstream` reports.
        "7.4.1",
        # Ahead of them, which is drift the same way.
        "7.5.0",
    ),
)
def test_init_realigns_an_inline_pin_in_downstream_jobs(tmp_path, monkeypatch, pinned):
    """The inline pin follows the `uses:` refs `init` writes, in either direction.

    The literal sits in a job body header-only sync never rewrites, so nothing
    else in this pass would touch it and the lint would go red until the next
    scheduled `sync-workflow-pins` run.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace(
            "echo hello",
            f"uvx --exclude-newer-package repomatic=P0D 'repomatic=={pinned}' metadata",
        ),
        encoding="UTF-8",
    )

    content = _init_workflow(tmp_path, monkeypatch, "tests.yaml")

    assert content is not None
    assert f"repomatic=={pinned}" not in content
    assert "'repomatic==7.4.2'" in content
    # The single-`=` cooldown escape hatch names a package, not a version.
    assert "--exclude-newer-package repomatic=P0D" in content


def test_init_lists_a_workflow_written_twice_once(tmp_path, monkeypatch):
    """A workflow the run writes twice is one updated file in the result.

    The header sync rewrites the stale header of this `tests.yaml`, then the
    inline pin realignment rewrites the pin in its job body. The report and the
    upgrade record read the result, so a second entry counts one file twice.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace(
            "echo hello",
            "uvx --exclude-newer-package repomatic=P0D 'repomatic==7.4.1' metadata",
        ),
        encoding="UTF-8",
    )
    monkeypatch.setattr(init_upgrade, "__version__", "7.4.2")
    monkeypatch.setattr(init_upgrade, "__git_tag_sha__", "a" * 40)

    result = run_init(
        output_dir=tmp_path,
        components=("workflows/tests.yaml",),
        cooldown=False,
        config=load_repomatic_config(),
    )

    assert result.updated == [".github/workflows/tests.yaml"]
    assert result.created == []


@pytest.mark.parametrize(
    "pinned",
    (
        # The pin moves, so the rewrite happens either way.
        "7.4.1",
        # Already at the target version: nothing to realign, and the exemption
        # is the only reason to write the file at all.
        "7.4.2",
    ),
)
def test_init_adds_a_missing_cooldown_exemption(tmp_path, monkeypatch, pinned):
    """A bare self-pin gets the exemption, or the command cannot resolve at all.

    Every workflow exports a `UV_EXCLUDE_NEWER`, and the pin `init` writes moves
    in lockstep with the `uses:` refs regardless of the cooldown, so it routinely
    names a release younger than that window. A bare `uvx 'repomatic==X.Y.Z'`
    left behind here fails to install the very version just written.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace(
            "echo hello", f"uvx --no-progress 'repomatic=={pinned}' metadata"
        ),
        encoding="UTF-8",
    )

    content = _init_workflow(tmp_path, monkeypatch, "tests.yaml")

    assert content is not None
    assert (
        "uvx --no-progress --exclude-newer-package repomatic=P0D "
        "'repomatic==7.4.2'" in content
    )


def test_init_warns_about_a_metadata_key_this_version_dropped(tmp_path, monkeypatch):
    """A workflow asking for a retired key is reported before the commit.

    An unknown key is a hard `UsageError`, so the mismatch takes down the
    metadata job and every job hanging off it on the first push.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace(
            "echo hello",
            "uvx 'repomatic==7.4.1' show-metadata harvest_yield test_matrix",
        ),
        encoding="UTF-8",
    )
    monkeypatch.setattr(init_upgrade, "__version__", "7.4.2")
    monkeypatch.setattr(init_upgrade, "__git_tag_sha__", "a" * 40)

    result = run_init_here(
        tmp_path, components=("workflows/tests.yaml",), cooldown=False
    )

    assert len(result.warnings) == 1
    assert "'harvest_yield'" in result.warnings[0]
    # The keys that do exist are not named.
    assert "test_matrix" not in result.warnings[0]


def test_init_warns_about_the_removed_metadata_alias(tmp_path, monkeypatch):
    """A workflow still calling the `metadata` alias is told to call `show-metadata`.

    `8.0.0` removed the alias, so the call fails the job as surely as a retired
    key does, keys or no keys.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace(
            "echo hello", "uvx 'repomatic==7.4.1' metadata test_matrix"
        ),
        encoding="UTF-8",
    )
    monkeypatch.setattr(init_upgrade, "__version__", "7.4.2")
    monkeypatch.setattr(init_upgrade, "__git_tag_sha__", "a" * 40)

    result = run_init_here(
        tmp_path, components=("workflows/tests.yaml",), cooldown=False
    )

    assert len(result.warnings) == 1
    assert "`repomatic metadata`" in result.warnings[0]
    assert "`repomatic show-metadata`" in result.warnings[0]


def test_init_warns_about_a_renamed_metadata_option(tmp_path, monkeypatch):
    """A workflow still passing `--format` is told to spell `--output-format`.

    `8.0.0` renamed the option, and header-only sync never rewrites the job body
    holding the call, so the job fails on the first push after the upgrade.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace(
            "echo hello",
            "uvx 'repomatic==7.4.1' show-metadata --format github-json test_matrix",
        ),
        encoding="UTF-8",
    )
    monkeypatch.setattr(init_upgrade, "__version__", "7.4.2")
    monkeypatch.setattr(init_upgrade, "__git_tag_sha__", "a" * 40)

    result = run_init_here(
        tmp_path, components=("workflows/tests.yaml",), cooldown=False
    )

    assert len(result.warnings) == 1
    assert "`--format` as `--output-format`" in result.warnings[0]


def test_init_skips_the_metadata_key_check_behind_a_cooldown(tmp_path, monkeypatch):
    """A pin held back to an older release is judged by no key set at all.

    The older release's keys cannot be read from this process, and this
    version's would blame a workflow that works.
    """
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace(
            "echo hello", "uvx 'repomatic==7.4.1' metadata harvest_yield"
        ),
        encoding="UTF-8",
    )
    monkeypatch.setattr(init_upgrade, "__version__", "7.4.2")
    monkeypatch.setattr(init_upgrade, "__git_tag_sha__", "a" * 40)

    result = run_init_here(
        tmp_path, components=("workflows/tests.yaml",), cooldown=False, version="v7.4.1"
    )

    assert result.warnings == []


def test_init_leaves_an_unrelated_pypi_pin_alone(tmp_path, monkeypatch):
    """Only the upstream toolkit's own literal is realigned, not every `==` pin."""
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        _DOWNSTREAM_TESTS_YAML.replace("echo hello", "uvx 'some-other-tool==1.2.3'"),
        encoding="UTF-8",
    )

    content = _init_workflow(tmp_path, monkeypatch, "tests.yaml")

    assert content is not None
    assert "some-other-tool==1.2.3" in content


def test_init_leaves_a_headerless_workflow_untouched(tmp_path, monkeypatch):
    """Without a `jobs:` line there is no boundary to splice the header onto."""
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text("---\nname: No Jobs\n", encoding="UTF-8")

    assert _init_workflow(tmp_path, monkeypatch, "tests.yaml") == "---\nname: No Jobs\n"


def test_init_header_sync_honors_paths_spec(tmp_path, monkeypatch):
    """The synced header carries the repository's own `paths:` filters."""
    target = tmp_path / ".github" / "workflows" / "tests.yaml"
    target.parent.mkdir(parents=True)
    target.write_text(
        '---\nname: stub\n"on":\n  push:\n    paths:\n      - placeholder\njobs:\n'
        "  stub:\n    runs-on: ubuntu-latest\n",
        encoding="UTF-8",
    )
    config = Config(workflow=WorkflowConfig(extra_paths=["recipe-specific.sh"]))

    content = _init_workflow(tmp_path, monkeypatch, "tests.yaml", config=config)

    assert content is not None
    assert "recipe-specific.sh" in content
    assert "placeholder" not in content


def test_init_header_sync_reads_source_paths_off_the_output_dir(tmp_path, monkeypatch):
    """The `paths:` filters name the package of the target, not of the caller.

    `init --output-dir` runs from another directory, whose `pyproject.toml`
    names another project.
    """
    caller = tmp_path / "caller"
    caller.mkdir()
    (caller / "pyproject.toml").write_text(
        '[project]\nname = "kiwi"\nversion = "1.0.0"\n', encoding="UTF-8"
    )
    target_root = tmp_path / "target"
    workflow = target_root / ".github" / "workflows" / "tests.yaml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(_DOWNSTREAM_TESTS_YAML, encoding="UTF-8")
    (target_root / "pyproject.toml").write_text(
        '[project]\nname = "papaya"\nversion = "1.0.0"\n', encoding="UTF-8"
    )
    monkeypatch.chdir(caller)

    content = _init_workflow(target_root, monkeypatch, "tests.yaml", config=Config())

    assert content is not None
    assert "papaya/**" in content
    assert "kiwi/**" not in content


def test_run_init_cooldown_steps_back_in_generated_pin(
    tmp_path, monkeypatch, pin_build
):
    """A fresh running version lands the stepped-back tag in the thin caller."""
    pin_build(sha="")
    # Dates chosen to be robust against the real clock resolve_default_pin
    # reads: 7.4.1 is always aged, 7.4.2 always fresh.
    monkeypatch.setattr(
        init_upgrade,
        "github_candidates",
        lambda _url: [
            Candidate("7.4.1", "2020-01-01", "v7.4.1"),
            Candidate("7.4.2", "2999-01-01", "v7.4.2"),
        ],
    )
    monkeypatch.setattr(init_upgrade, "resolve_tag_to_sha", lambda _url, _tag: "")
    result = run_init_here(tmp_path, components=("workflows",))
    autofix = (tmp_path / ".github" / "workflows" / "autofix.yaml").read_text(
        encoding="UTF-8"
    )
    assert "kdeldycke/repomatic/.github/workflows/autofix.yaml@v7.4.1" in autofix
    # The step-back surfaces in the init summary, not only the log.
    assert any("v7.4.1" in w for w in result.warnings)


def test_init_default_components():
    """Verify default selection includes expected components."""
    defaults = BARE_INIT_COMPONENTS
    assert "changelog" in defaults
    assert "labels" in defaults
    assert "skills" in defaults
    assert "workflows" in defaults
    # Tool configs should not be in defaults.
    assert "ruff" not in defaults
    assert "bumpversion" not in defaults


def test_init_creates_all_default_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify all default component files are created (with no exclusions)."""
    write_project(tmp_path, monkeypatch, 'include = ["skills", "subagents"]\n')

    result = run_init_here(tmp_path)

    # All components: agents, changelog, skills, workflows. Opt-in workflows
    # are excluded by default, and ephemeral components never materialize on a
    # bare init. Awesome-only skills are included because ``include =
    # ["skills"]`` bypasses scope filtering.
    config_file_count = sum(
        written_file_count(f)
        for c in COMPONENTS
        if isinstance(c, BundledComponent) and not c.ephemeral
        for f in c.files
    )
    opt_in_count = sum(1 for f in COMPONENTS_BY_NAME["workflows"].files if f.config_key)
    default_workflows = len(REUSABLE_WORKFLOWS) - opt_in_count
    expected_count = default_workflows + config_file_count + 1
    assert len(result.created) == expected_count
    assert len(result.skipped) == 0
    assert len(result.warnings) == 0

    # Verify workflow files exist (excluding opt-in workflows).
    for filename in REUSABLE_WORKFLOWS:
        if filename not in _OPT_IN_IDS:
            assert (tmp_path / ".github" / "workflows" / filename).exists()

    # The ephemeral label definitions stay out of the tree until named
    # explicitly. The two `labeller-*.yaml` rule files are never written at
    # all now: `apply-labels` reads them straight out of the package.
    assert not (tmp_path / "labels.toml").exists()
    assert not (tmp_path / ".github" / "labeller-file-based.yaml").exists()
    assert not (tmp_path / ".github" / "labeller-content-based.yaml").exists()

    # Verify changelog exists.
    assert (tmp_path / "changelog.md").exists()


def test_init_creates_changelog(tmp_path: Path):
    """A new changelog opens on an unreleased section the changelog code reads."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "papaya"\nversion = "1.2.3.dev0"\n', encoding="UTF-8"
    )
    result = run_init(
        output_dir=tmp_path,
        components=("changelog",),
        repo_slug="fruit/papaya",
        config=Config(),
    )

    content = (tmp_path / "changelog.md").read_text(encoding="UTF-8")
    assert content.startswith(CHANGELOG_HEADER)
    heading = HEADING_PARTS_PATTERN.search(content)
    assert heading is not None
    assert heading["version"] == "1.2.3.dev0"
    assert heading["date"] == "unreleased"
    assert heading["url"] == "https://github.com/fruit/papaya/compare/main...main"
    assert Changelog(content).decompose_version("1.2.3.dev0").date == "unreleased"
    assert "changelog.md" in result.created


def test_init_changelog_stub_without_a_version(tmp_path: Path):
    """With no version to name in a heading, the stub is the header alone."""
    run_init(
        output_dir=tmp_path,
        components=("changelog",),
        repo_slug="fruit/papaya",
        config=Config(),
    )

    content = (tmp_path / "changelog.md").read_text(encoding="UTF-8")
    assert content == CHANGELOG_HEADER


def test_init_creates_parent_dirs(tmp_path: Path):
    """Verify .github/workflows/ is created automatically."""
    assert not (tmp_path / ".github").exists()
    run_init_here(tmp_path, components=("workflows",))
    assert (tmp_path / ".github" / "workflows").is_dir()


def test_init_workflow_paths_config_flows_to_generated_files(tmp_path: Path):
    """`[tool.repomatic.workflow]` paths knobs reach the generated workflows.

    End-to-end check that a `Config` carrying `extra_paths`, `ignore_paths`,
    per-workflow `extend_paths` and per-workflow `paths` overrides is honored by
    `_write_workflows` when rendering thin callers.
    """
    config = Config(
        workflow=WorkflowConfig(
            extra_paths=["repo-specific.sh"],
            extend_paths={
                "changelog.yaml": ["recipes/**"],
                "docs.yaml": ["never-applied.toml"],
            },
            ignore_paths=["uv.lock"],
            paths={"docs.yaml": ["only-this.json5"]},
        ),
    )
    run_init(
        output_dir=tmp_path,
        components=("workflows",),
        config=config,
    )

    # Per-workflow override replaces the docs.yaml caller's paths.
    docs = (tmp_path / ".github" / "workflows" / "docs.yaml").read_text(
        encoding="UTF-8",
    )
    assert "only-this.json5" in docs
    # Override skips the other knobs: extras don't leak to overridden workflows.
    assert "repo-specific.sh" not in docs
    assert "never-applied.toml" not in docs

    # changelog.yaml has push.paths in canonical and is not overridden, so the
    # global knobs and its own extension apply.
    changelog = (tmp_path / ".github" / "workflows" / "changelog.yaml").read_text(
        encoding="UTF-8",
    )
    assert "repo-specific.sh" in changelog
    assert "recipes/**" in changelog
    assert "uv.lock" not in changelog
    # Untouched canonical entries survive.
    assert "changelog.md" in changelog


def test_init_workflow_sync_disabled_leaves_workflows_untouched(tmp_path: Path):
    """`[tool.repomatic.workflow] sync = false` skips workflow generation.

    Like the other `*.sync` toggles, the opt-out writes nothing and leaves any
    existing workflow file untouched rather than overwriting or deleting it.
    Applies even when `workflows` is named explicitly.
    """
    workflows_dir = tmp_path / ".github" / "workflows"
    workflows_dir.mkdir(parents=True)
    custom = workflows_dir / "lint.yaml"
    custom.write_text("# hand-written\n", encoding="UTF-8")

    config = Config(workflow=WorkflowConfig(sync=False))
    result = run_init(
        output_dir=tmp_path,
        components=("workflows",),
        config=config,
    )

    touched = [
        p
        for p in (*result.created, *result.updated)
        if p.startswith(".github/workflows/")
    ]
    assert touched == []
    assert custom.read_text(encoding="UTF-8") == "# hand-written\n"


def test_init_existing_changelog_skipped(tmp_path: Path):
    """Verify existing changelog is not overwritten."""
    changelog = tmp_path / "changelog.md"
    changelog.write_text("# My existing changelog\n", encoding="UTF-8")

    result = run_init_here(tmp_path, components=("changelog",))

    assert "changelog.md" in result.skipped
    # Content should not be overwritten.
    assert changelog.read_text(encoding="UTF-8") == "# My existing changelog\n"


def test_init_idempotent(tmp_path: Path):
    """Verify a second run with no on-disk changes produces no updates.

    Re-running `repomatic init` against an unchanged tree must be a no-op:
    files identical to what `init` would write are not reported as updated.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "fruitbasket"\nversion = "0.1.0"\n',
        encoding="UTF-8",
    )

    result1 = run_init_here(tmp_path)
    assert len(result1.created) > 0
    assert len(result1.updated) == 0
    assert len(result1.skipped) == 0

    result2 = run_init_here(tmp_path)
    assert len(result2.created) == 0
    assert len(result2.updated) == 0
    # Only changelog is skipped (never overwritten).
    assert result2.skipped == ["changelog.md"]


@pytest.mark.parametrize(
    "component",
    [
        "workflows",
        "skills",
        "labels",
        "plugin",
    ],
)
def test_init_per_component_idempotent(tmp_path: Path, component: str):
    """Verify re-running a single-component init produces no spurious updates.

    Locks in the per-component no-op behavior: when bundled content matches
    what is already on disk, the second run must not report any file as
    `updated`. Regression guard for skills/workflows wrongly flagged as
    updated when their content was unchanged.
    """
    first = run_init_here(tmp_path, components=(component,))
    assert len(first.created) > 0
    assert len(first.updated) == 0

    second = run_init_here(tmp_path, components=(component,))
    assert second.created == []
    assert second.updated == []


def test_init_only_labels(tmp_path: Path):
    """Verify only label files are created."""
    result = run_init_here(tmp_path, components=("labels",))

    created_set = set(result.created)
    assert created_set == {"labels.toml"}

    # No workflows or changelog should be created.
    for filename in REUSABLE_WORKFLOWS:
        assert f".github/workflows/{filename}" not in created_set
    assert "changelog.md" not in created_set


def test_init_labels_downloads_the_extra_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A `labels.extra-files` URL lands in `extra-labels/`, and a re-run is a no-op."""
    write_project(
        tmp_path,
        monkeypatch,
        'labels.extra-files = ["https://example.com/orchard/shared.toml"]\n',
    )
    definitions = b'[[profiles.default.labels]]\nname = "papaya"\n'
    monkeypatch.setattr("repomatic.init.run.get_bytes", lambda url: definitions)

    first = run_init_here(tmp_path, components=("labels",))
    assert first.created == ["labels.toml", "extra-labels/shared.toml"]
    assert (tmp_path / "extra-labels" / "shared.toml").read_bytes() == definitions

    second = run_init_here(tmp_path, components=("labels",))
    assert second.created == []
    assert second.updated == []


def test_init_only_skills(tmp_path: Path):
    """Verify only skill files are created.

    Scope exclusions are bypassed when components are explicitly requested, so
    every skill is created, awesome-only ones included. The count is read off
    the registry rather than written here: a literal makes adding a skill fail
    a test that has nothing to say about it.
    """
    result = run_init_here(tmp_path, components=("skills",))

    created_set = set(result.created)
    assert len(created_set) == sum(
        written_file_count(f) for f in COMPONENTS_BY_NAME["skills"].files
    )

    # Verify all skill files are created, including awesome-only ones.
    for name in (
        "av-false-positive",
        "awesome-triage",
        "babysit-ci",
        "benchmark-update",
        "brand-assets",
        "file-bug-report",
        "github-housekeeping",
        "repomatic-changelog",
        "repomatic-deps",
        "repomatic-init",
        "repomatic-ship",
        "repomatic-topics",
        "repomatic-upgrade",
        "sphinx-docs-sync",
        "translation-sync",
        "upstream-audit",
    ):
        rel = f".claude/skills/{name}/SKILL.md"
        assert rel in created_set
        assert (tmp_path / ".claude" / "skills" / name / "SKILL.md").exists()

    # No workflows or changelog should be created.
    assert "changelog.md" not in created_set


def test_skills_consistency():
    """Verify all .claude/skills/ directories have matching entries in code.

    Guards against adding a skill definition to ``.claude/skills/`` without
    registering it in the component registry, ``SKILL_PHASES``, and the
    ``repomatic/data/`` symlinks.
    """
    # Collect skill directories from the filesystem.
    skills_dir = Path(__file__).resolve().parents[1] / ".claude" / "skills"
    fs_skills = {p.parent.name for p in skills_dir.glob("*/SKILL.md")}

    # Collect skills registered in the component registry.
    component_skills = {entry.file_id for entry in COMPONENTS_BY_NAME["skills"].files}

    # Collect skills registered in SKILL_PHASES.
    phase_skills = set(SKILL_PHASES)

    # Collect data symlinks.
    data_dir = Path(__file__).resolve().parents[1] / "repomatic" / "data"
    data_skills = {p.parent.name for p in data_dir.glob("skills/*/SKILL.md")}

    assert fs_skills == component_skills, (
        f"Registry mismatch: "
        f"missing={fs_skills - component_skills}, "
        f"extra={component_skills - fs_skills}"
    )
    assert fs_skills == data_skills, (
        f"Data symlinks mismatch: "
        f"missing={fs_skills - data_skills}, "
        f"extra={data_skills - fs_skills}"
    )
    assert fs_skills == phase_skills, (
        f"SKILL_PHASES mismatch: "
        f"missing={fs_skills - phase_skills}, "
        f"stale={phase_skills - fs_skills}"
    )


def test_every_skill_phase_is_orderable():
    """`list-skills` orders its rows by `SKILL_PHASE_ORDER.index()`.

    The two constants are declared apart: one names the phase of each registry
    entry, the other the lifecycle order they render in. A phase in the first
    and not the second used to drop its skill from the listing without a word,
    and now raises instead, so the roster can no longer go quietly short.
    """
    strays = set(SKILL_PHASES.values()) - set(SKILL_PHASE_ORDER)
    assert not strays, f"Phases with no rank in SKILL_PHASE_ORDER: {sorted(strays)}."


def test_init_only_workflows(tmp_path: Path):
    """Verify only workflow files are created.

    Pinned to a default `Config` rather than the ambient one: config discovery
    walks up from the working directory, so this repository's own
    `[tool.repomatic]` would otherwise decide which opt-in workflows the
    assertions below expect, and enabling one here would fail the test.
    """
    result = run_init(output_dir=tmp_path, components=("workflows",), config=Config())

    created_set = set(result.created)
    # Opt-in workflows are excluded by default.
    for filename in REUSABLE_WORKFLOWS:
        if filename in _OPT_IN_IDS:
            assert f".github/workflows/{filename}" not in created_set
        else:
            assert f".github/workflows/{filename}" in created_set

    # No config files or changelog.
    assert "changelog.md" not in created_set


def test_init_always_overwrites_managed_files(tmp_path: Path):
    """Verify managed files are always replaced on re-run."""
    # Create a workflow file with old content.
    workflows_dir = tmp_path / ".github" / "workflows"
    workflows_dir.mkdir(parents=True)
    target = workflows_dir / "lint.yaml"
    target.write_text("# Old content\n", encoding="UTF-8")

    result = run_init_here(tmp_path, components=("workflows",))

    assert ".github/workflows/lint.yaml" in result.updated
    assert len(result.skipped) == 0
    # Content should be replaced.
    content = target.read_text(encoding="UTF-8")
    assert content != "# Old content\n"


def test_init_changelog_never_overwritten(tmp_path: Path):
    """Verify an existing changelog.md is never overwritten."""
    changelog = tmp_path / "changelog.md"
    changelog.write_text("# Old content\n", encoding="UTF-8")

    result = run_init_here(tmp_path, components=("changelog",))

    assert "changelog.md" in result.skipped
    assert len(result.created) == 0
    assert len(result.updated) == 0
    # Content should be preserved.
    content = changelog.read_text(encoding="UTF-8")
    assert content == "# Old content\n"


def test_init_tool_configs_no_pyproject(tmp_path: Path):
    """Verify warning when pyproject.toml is missing."""
    result = run_init_here(tmp_path, components=("ruff",))

    assert len(result.warnings) == 1
    assert "pyproject.toml not found" in result.warnings[0]


def test_init_version_pinned(tmp_path: Path):
    """Verify generated workflows contain the specified version pin."""
    run_init_here(tmp_path, components=("workflows",), version="v5.9.1")

    # Check that generated workflow files contain the version pin.
    # Opt-in workflows are excluded by default.
    for filename in REUSABLE_WORKFLOWS:
        if filename in _OPT_IN_IDS:
            continue
        wf_path = tmp_path / ".github" / "workflows" / filename
        content = wf_path.read_text(encoding="UTF-8")
        assert "@v5.9.1" in content


def test_init_with_specific_tool_configs(tmp_path: Path):
    """Verify multiple tool configs are merged into pyproject.toml."""
    # Create a minimal pyproject.toml.
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test-project"\nversion = "0.1.0"\n',
        encoding="UTF-8",
    )

    result = run_init_here(tmp_path, components=("ruff", "bumpversion"))

    assert len(result.warnings) == 0

    # Verify requested tool sections were merged.
    content = pyproject.read_text(encoding="UTF-8")
    assert "[tool.ruff]" in content
    assert "[tool.bumpversion]" in content


def test_init_tool_configs_report_pyproject_once_as_updated(tmp_path: Path):
    """Merging several sections writes `pyproject.toml` once, as an update.

    The file exists before the merge, so it is never reported as created,
    whichever sections are new, and never listed twice.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test-project"\nversion = "0.1.0"\n\n'
        '[tool.typos.default]\nextend-ignore-re = ["papaya"]\n',
        encoding="UTF-8",
    )

    result = run_init_here(tmp_path, components=("ruff", "ty", "typos"))

    assert result.updated == ["pyproject.toml"]
    assert "pyproject.toml" not in result.created
    content = pyproject.read_text(encoding="UTF-8")
    assert "[tool.ruff]" in content
    assert "[tool.ty]" in content
    assert "papaya" in content


def test_init_tool_configs_leave_an_up_to_date_pyproject_alone(tmp_path: Path):
    """A second merge of the same sections reports nothing."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test-project"\nversion = "0.1.0"\n',
        encoding="UTF-8",
    )
    run_init(output_dir=tmp_path, components=("ruff",), config=Config())

    result = run_init(output_dir=tmp_path, components=("ruff",), config=Config())

    assert result.created == []
    assert result.updated == []


def test_init_with_single_tool_config(tmp_path: Path):
    """Verify only requested tool config is merged."""
    # Create a minimal pyproject.toml.
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test-project"\nversion = "0.1.0"\n',
        encoding="UTF-8",
    )

    run_init_here(tmp_path, components=("ruff",))

    # Only ruff should be merged, not bumpversion.
    content = pyproject.read_text(encoding="UTF-8")
    assert "[tool.ruff]" in content
    assert "[tool.bumpversion]" not in content


# --- Bumpversion config update tests ---


# Minimal pyproject with existing bumpversion config (no dev versioning).
PYPROJECT_WITH_BUMPVERSION = """\
[project]
name = "test-project"
version = "7.5.3.dev0"

[tool.bumpversion]
current_version = "7.5.3.dev0"
allow_dirty = true
parse = "(?P<major>\\\\d+)\\\\.(?P<minor>\\\\d+)\\\\.(?P<patch>\\\\d+)(\\\\.dev(?P<dev>\\\\d+))?"
serialize = [
  "{major}.{minor}.{patch}.dev{dev}",
  "{major}.{minor}.{patch}",
]

[[tool.bumpversion.files]]
filename = "./pyproject.toml"
search = 'version = "{current_version}"'
replace = 'version = "{new_version}"'

[[tool.bumpversion.files]]
filename = "./changelog.md"
search = "## [{current_version} (unreleased)]("
replace = "## [{new_version} (unreleased)]("
"""  # noqa: E501


# Mirrors the motivating downstream case (kdeldycke/dotfiles): a non-Python repo
# that carries its own `[tool.typos]` (project-specific excludes and a couple of
# local identifiers/words) but never received the bundled canonical identifiers.
# The local entries use domain-neutral placeholders `typos` does not flag, so
# the `fix-typos` job cannot rewrite this fixture.
PYPROJECT_WITH_TYPOS = """\
[tool.typos]
files.extend-exclude = ["assets/Monokai Soda.terminal"]

[tool.typos.default.extend-identifiers]
getForecastForCity = "getForecastForCity"

[tool.typos.default.extend-words]
monsoon = "monsoon"
"""


def _canonical_typos_identifiers() -> dict[str, str]:
    """Canonical proper-noun identifiers bundled in `repomatic/data/typos.toml`.

    Loaded from the template so tests can assert on the canonical map of
    misspelled keys to corrected values without writing those misspelled keys as
    literals here, which the `fix-typos` job would otherwise "correct".
    """
    parsed = tomlrt.loads(get_data_content("typos.toml"))
    identifiers = parsed["default"]["extend-identifiers"]
    return {str(k): str(v) for k, v in identifiers.items()}


def _make_pyproject_with_template_bumpversion(
    toml_file, version: str = "7.5.3.dev0"
) -> str:
    """Generate a pyproject.toml with the bumpversion section from the template.

    Used as a fixture for tests that need an already-up-to-date config. The
    merge takes `current_version` from the `[project] version` of the seed.
    """
    base = f'[project]\nname = "test-project"\nversion = "{version}"\n'
    result = init_config("bumpversion", toml_file(base))
    assert result is not None
    return result


def test_syncs_bumpversion_template_keys(tmp_path: Path) -> None:
    """Verify template keys are synced into existing bumpversion config."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_BUMPVERSION, encoding="UTF-8")

    result = init_config("bumpversion", pyproject)

    assert result is not None
    assert "ignore_missing_files = true" in result
    assert "parts.dev.values = " in result


def test_replaces_bumpversion_files_from_template(tmp_path: Path) -> None:
    """Verify [[tool.bumpversion.files]] entries come from the template."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_BUMPVERSION, encoding="UTF-8")

    result = init_config("bumpversion", pyproject)

    assert result is not None
    assert "[[tool.bumpversion.files]]" in result
    # Template entries are present.
    assert 'filename = "./pyproject.toml"' in result
    assert 'filename = "./changelog.md"' in result
    assert 'filename = "./citation.cff"' in result
    assert 'glob = "./**/__init__.py"' in result


def test_preserves_other_pyproject_sections(tmp_path: Path) -> None:
    """Verify [project] and other sections are unchanged."""
    content = (
        '[project]\nname = "test-project"\nversion = "2.0.0.dev0"\n\n'
        "[tool.ruff]\npreview = true\n\n"
        "[tool.bumpversion]\n"
        'current_version = "2.0.0.dev0"\n'
        "allow_dirty = true\n"
        'parse = "(?P<major>\\\\d+)"\n\n'
        "[[tool.bumpversion.files]]\n"
        'filename = "./pyproject.toml"\n'
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    result = init_config("bumpversion", pyproject)

    assert result is not None
    assert 'name = "test-project"' in result
    assert "[tool.ruff]" in result
    assert "preview = true" in result


def test_skips_already_up_to_date(tmp_path: Path, toml_file) -> None:
    """Verify config matching the template returns None (no changes needed)."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        _make_pyproject_with_template_bumpversion(toml_file), encoding="UTF-8"
    )

    result = init_config("bumpversion", pyproject)

    assert result is None


@pytest.mark.parametrize(
    ("content", "expected"),
    (
        pytest.param(
            '[project]\nname = "papaya"\nversion = "0.0.1"\n',
            "0.0.1",
            id="new-section",
        ),
        pytest.param(
            '[project]\nname = "papaya"\nversion = "3.1.4"\n\n'
            "[tool.bumpversion]\nallow_dirty = true\n",
            "3.1.4",
            id="section-without-current-version",
        ),
        pytest.param(
            '[project]\nname = "papaya"\nversion = "2.0.0"\n\n'
            '[tool.bumpversion]\ncurrent_version = "1.9.0"\n',
            "1.9.0",
            id="local-current-version-wins",
        ),
        pytest.param(
            '[project]\nname = "papaya"\nversion = "1.2.3"\n\n'
            '[tool.bumpversion]\ncurrent_version = "{placeholder}"\n',
            "1.2.3",
            id="stored-placeholder-replaced",
        ),
        pytest.param(
            '[project]\nname = "papaya"\ndynamic = ["version"]\n',
            # The template placeholder, read in the test body.
            None,
            id="no-project-version",
        ),
        pytest.param(
            '[project]\nname = "papaya"\ndynamic = ["version"]\n\n'
            '[tool.bumpversion]\ncurrent_version = "{placeholder}"\n',
            None,
            id="stored-placeholder-without-project-version",
        ),
    ),
)
def test_bumpversion_current_version_follows_the_project(
    toml_file, content: str, expected: str | None
) -> None:
    """The synced `current_version` is the version the project declares.

    The `[[files]]` rule for `[project] version` searches for
    `current_version`, so a template placeholder that differs from the project
    version fails the first bump. A `current_version` the section already sets
    is kept, unless it is the placeholder an older template wrote. The
    placeholder lands only in a project that declares no version.
    """
    placeholder = _template("bumpversion.toml")["current_version"]
    result = init_config(
        "bumpversion", toml_file(content.replace("{placeholder}", placeholder))
    )

    assert result is not None
    synced = tomlrt.loads(result)["tool"]["bumpversion"]["current_version"]
    assert synced == (expected or placeholder)


def test_bumpversion_rules_tolerate_a_bare_project(toml_file) -> None:
    """Every rule for `pyproject.toml` matches a bare project, or tolerates a miss.

    bump-my-version fails the whole bump when the `search` of a rule finds
    nothing in its file, unless the rule sets `ignore_missing_version`. A bare
    project has a `pyproject.toml` with only `[project] name` and `version`, so
    a rule for an optional line, like the `urls.Download` link or the
    `[tool.nuitka]` versions, must set it. Rules for the other files need
    nothing: the global `ignore_missing_files` skips a file that is absent.

    The match is the one bump-my-version makes: the `search` of the rule with
    `current_version` filled in, regex-escaped for a `regex` rule, against the
    whole file. A version with no `.devN` suffix renders the same under every
    `serialize` format.
    """
    version = "3.1.4"
    path = toml_file(f'[project]\nname = "papaya"\nversion = "{version}"\n')
    merged = init_config("bumpversion", path)
    assert merged is not None

    failing = []
    for rule in tomlrt.loads(merged)["tool"]["bumpversion"]["files"]:
        if rule.get("filename") != "./pyproject.toml":
            continue
        if rule.get("regex"):
            pattern = rule["search"].format(current_version=re.escape(version))
            found = re.search(pattern, merged) is not None
        else:
            found = rule["search"].format(current_version=version) in merged
        if not found and not rule.get("ignore_missing_version"):
            failing.append(rule["search"])

    assert not failing, (
        "These [tool.bumpversion] rules find nothing in a bare pyproject.toml, "
        f"so every bump fails there: {failing}. Set ignore_missing_version on "
        "them in repomatic/data/bumpversion.toml and in pyproject.toml."
    )


def _tool_section(text: str, tool_section: str) -> str:
    """Extract the textual `[tool.X]` block, including any `[[...]]` sub-tables.

    `tool_section` is the dotted path without brackets (like ``tool.bumpversion``).
    Spans from the header to the next unrelated table, preserving key order,
    indentation, and comments (unlike an order-blind parsed-dict view).
    """
    header = f"[{tool_section}]"
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.strip() == header)
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if not lines[i].startswith("["):
            continue
        body = lines[i].lstrip("[")
        if body == f"{tool_section}]" or body.startswith(f"{tool_section}."):
            continue
        end = i
        break
    return "\n".join(lines[start:end]).rstrip()


def _format_with_pinned_pyproject_fmt(*paths: Path) -> None:
    """Format *paths* in place with the `pyproject-fmt` the registry pins.

    Skips the calling test when `uvx` cannot fetch or run it, as in offline
    local development: CI is the enforcement point.
    """
    spec = TOOL_REGISTRY["pyproject-fmt"]
    try:
        result = subprocess.run(
            ["uvx", "--no-progress", spec.pypi_pin, *map(str, paths)],
            check=False,
            capture_output=True,
            encoding="UTF-8",
            timeout=180,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        pytest.skip(f"pyproject-fmt {spec.version} unavailable: {exc}")
    # pyproject-fmt returns 0 (no change) or 1 (reformatted); anything else means
    # it could not run (e.g. uvx failed to fetch it), so skip rather than misread
    # an unmodified file as a passing fixed point.
    if result.returncode not in (0, 1):
        pytest.skip(f"pyproject-fmt {spec.version} could not run: {result.stderr}")


@pytest.mark.repo_maintenance
def test_bumpversion_template_is_pyproject_fmt_fixed_point(tmp_path: Path) -> None:
    """`sync-bumpversion` output must already be a fixed point of pyproject-fmt.

    `sync-bumpversion` rewrites `[tool.bumpversion]` from the bundled template,
    while `format-pyproject` reorders the same keys with pyproject-fmt. When the
    template's key order diverges from pyproject-fmt's, the two autofix jobs
    ping-pong: one PR imposes the template order, the next reverts it.

    The in-tree `pyproject.toml` has been processed by `format-pyproject`, so its
    `[tool.bumpversion]` block is the canonical pyproject-fmt output. Asserting the
    freshly merged template equals it textually (modulo `current_version`, the only
    preserved key) locks the order. Unlike `test_template_matches_own_pyproject`,
    which compares parsed dicts, this compares text, so it catches key-order drift.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test-project"\nversion = "1.0.0.dev0"\n', encoding="UTF-8"
    )
    merged = init_config("bumpversion", pyproject)
    assert merged is not None

    own = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(
        encoding="UTF-8"
    )

    def normalize(toml_text: str) -> str:
        section = _tool_section(toml_text, "tool.bumpversion")
        return re.sub(r'current_version = "[^"]*"', "current_version = ", section)

    assert normalize(merged) == normalize(own), (
        "Bundled bumpversion template diverges from the pyproject-fmt-formatted "
        "[tool.bumpversion] in pyproject.toml. sync-bumpversion and format-pyproject "
        "will ping-pong on every push. Reorder repomatic/data/bumpversion.toml to "
        "match pyproject-fmt's output."
    )


PACKAGE_INIT = "repomatic/__init__.py"
"""The package file holding the version copy only a `glob` rule reaches."""

PROJECT_VERSION_LABEL = "[project] version"
CURRENT_VERSION_LABEL = "[tool.bumpversion] current_version"
PACKAGE_VERSION_LABEL = f"{PACKAGE_INIT} __version__"
"""The label `_version_copies` gives each copy of the version."""

DUNDER_VERSION_RE = re.compile(r'^__version__ = "(?P<version>[^"]+)"', re.MULTILINE)
"""The assignment holding the package's copy of the version."""


def _version_copies(root: Path) -> dict[str, str]:
    """Every copy of the version in a checkout, labelled by where it lives.

    :param root: Root of the checkout to read.
    :return: Each label above, mapped to the version that file holds.
    """
    doc = tomlrt.loads((root / "pyproject.toml").read_text(encoding="UTF-8"))
    found = DUNDER_VERSION_RE.search((root / PACKAGE_INIT).read_text(encoding="UTF-8"))
    assert found is not None, f"No __version__ assignment in {PACKAGE_INIT}."
    return {
        PROJECT_VERSION_LABEL: doc["project"]["version"],
        CURRENT_VERSION_LABEL: doc["tool"]["bumpversion"]["current_version"],
        PACKAGE_VERSION_LABEL: found.group("version"),
    }


def _version_copy_disagreement(root: Path) -> str:
    """Report the version copies of a checkout that hold different values.

    :param root: Root of the checkout to read.
    :return: Each copy and its value, or an empty string when all three agree.
    """
    copies = _version_copies(root)
    if len(set(copies.values())) == 1:
        return ""
    return ", ".join(f"{label} is {value}" for label, value in copies.items())


def _rules_reaching_package_init(root: Path) -> list[str]:
    """The `[tool.bumpversion]` file rules that reach the package's version.

    `pathlib` reads the patterns: its `**` recurses like the `GLOBSTAR` flag
    bump-my-version passes to `wcmatch`. It also descends into a hidden
    directory, which `wcmatch` does not, so only the membership of
    {data}`PACKAGE_INIT` is read from the result.

    :param root: Root of the checkout to read.
    :return: Each rule that reaches it, as its `glob` or `filename` line.
    """
    doc = tomlrt.loads((root / "pyproject.toml").read_text(encoding="UTF-8"))
    reaching = []
    for entry in doc["tool"]["bumpversion"].get("files", []):
        pattern = entry.get("glob")
        if pattern:
            matched = {path.relative_to(root).as_posix() for path in root.glob(pattern)}
            if PACKAGE_INIT in matched:
                reaching.append(f'glob = "{pattern}"')
            continue
        filename = entry.get("filename")
        if filename and Path(filename).as_posix() == PACKAGE_INIT:
            reaching.append(f'filename = "{filename}"')
    return reaching


def _seed_project(
    root: Path, *, files_entry: str = 'glob = "./**/__init__.py"', diverged: str = ""
) -> None:
    """Write a checkout holding the three copies of one version.

    :param root: Directory to write into.
    :param files_entry: Body of the single `[[tool.bumpversion.files]]` entry.
    :param diverged: Label of the copy to leave one version behind, as
        {func}`_version_copies` spells it. Empty keeps the three in step.
    """
    current = "1.2.4.dev0"
    copies = {
        PROJECT_VERSION_LABEL: current,
        CURRENT_VERSION_LABEL: current,
        PACKAGE_VERSION_LABEL: current,
    }
    if diverged:
        copies[diverged] = "1.2.3"
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "papaya"\nversion = "{copies[PROJECT_VERSION_LABEL]}"\n'
        f"\n[tool.bumpversion]\n"
        f'current_version = "{copies[CURRENT_VERSION_LABEL]}"\n'
        f"\n[[tool.bumpversion.files]]\n{files_entry}\n",
        encoding="UTF-8",
    )
    package_init = root / PACKAGE_INIT
    package_init.parent.mkdir(parents=True, exist_ok=True)
    package_init.write_text(
        f'__version__ = "{copies[PACKAGE_VERSION_LABEL]}"\n', encoding="UTF-8"
    )


@pytest.mark.repo_maintenance
def test_version_copies_agree() -> None:
    """The three copies of this project's version hold one value.

    A bump rewrites all three, but only through the file rules of
    `[tool.bumpversion]`, and a rule that matches nothing is skipped without a
    word: the template sets `ignore_missing_files` globally, which is also the
    flag suppressing the `FileNotFoundError` upstream added for a non-matching
    `glob` in `1.6.4`
    ([callowayproject/bump-my-version#146](https://github.com/callowayproject/bump-my-version/issues/146)).
    A release would then ship a wheel whose `__version__` still names the
    previous version, and `resolve_default_pin`, the plugin manifest stamp and
    the PR-body footer all read `__version__`.
    """
    disagreement = _version_copy_disagreement(PROJECT_ROOT)
    assert not disagreement, f"Version copies disagree: {disagreement}."


@pytest.mark.repo_maintenance
def test_bumpversion_rules_reach_the_package_version() -> None:
    """A `[tool.bumpversion]` file rule matches `repomatic/__init__.py`.

    Fails on the cause {func}`test_version_copies_agree` reports only once a
    bump has run: a layout change moving the package out of the `glob`
    pattern's reach, which no release run notices.
    """
    assert _rules_reaching_package_init(PROJECT_ROOT), (
        f"No [tool.bumpversion] file rule matches {PACKAGE_INIT}, so a bump "
        "leaves its __version__ behind. Widen the glob in "
        "repomatic/data/bumpversion.toml and in pyproject.toml."
    )


@pytest.mark.parametrize(
    "diverged",
    [PROJECT_VERSION_LABEL, CURRENT_VERSION_LABEL, PACKAGE_VERSION_LABEL],
)
def test_version_copy_disagreement_names_the_stale_copy(
    tmp_path: Path, diverged: str
) -> None:
    """One copy left behind is reported, and named.

    The same tree with all three in step reports nothing, so the message names
    the perturbation rather than the fixture.
    """
    in_step = tmp_path / "in-step"
    in_step.mkdir()
    _seed_project(in_step)
    assert not _version_copy_disagreement(in_step)

    stale = tmp_path / "stale"
    stale.mkdir()
    _seed_project(stale, diverged=diverged)
    assert diverged in _version_copy_disagreement(stale)


@pytest.mark.parametrize(
    ("files_entry", "reaches"),
    [
        ('glob = "./**/__init__.py"', True),
        ('glob = "./src/**/__init__.py"', False),
        ('filename = "./repomatic/__init__.py"', True),
    ],
    ids=("glob-reaches", "glob-misses", "filename-reaches"),
)
def test_rule_reach_follows_the_configured_pattern(
    tmp_path: Path, files_entry: str, reaches: bool
) -> None:
    """A rule that misses the package is reported as not reaching it."""
    _seed_project(tmp_path, files_entry=files_entry)
    assert bool(_rules_reaching_package_init(tmp_path)) is reaches


@pytest.mark.once
@pytest.mark.parametrize(
    "config_type",
    sorted(c.name for c in SyncMode.ONGOING.components()),
)
def test_ongoing_sync_template_survives_pyproject_fmt(
    config_type: str, tmp_path: Path
) -> None:
    """Templates re-synced into pyproject.toml must be pyproject-fmt fixed points.

    A config that `repomatic init` re-merges on every push (``sync_mode=ONGOING``,
    via the `sync-bumpversion` job or a bare `repomatic init` in `sync-repomatic`)
    shares `pyproject.toml` with `format-pyproject`. If its bundled template is not
    already in pyproject-fmt's canonical form, the two autofix jobs ping-pong: one
    rewrites the section, the next reformats it.

    This merges each template into a throwaway `pyproject.toml`, runs the pinned
    pyproject-fmt over it, and asserts the `[tool.X]` block is unchanged. It is the
    category guard for the bumpversion ↔ format-pyproject loop, and also covers
    scope-specific templates (lychee, opted into a Python project) that have no
    in-tree section to compare against.

    Marked `once`: it shells out to pyproject-fmt via uvx, so a single runner
    suffices. Skipped when pyproject-fmt cannot be fetched (offline local dev);
    CI is the enforcement point.
    """
    comp = COMPONENTS_BY_NAME[config_type]
    assert isinstance(comp, ToolConfigComponent)

    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test-project"\nversion = "1.0.0"\n', encoding="UTF-8"
    )
    merged = init_config(config_type, pyproject)
    assert merged is not None
    pyproject.write_text(merged, encoding="UTF-8")

    before = _tool_section(merged, comp.tool_section)
    _format_with_pinned_pyproject_fmt(pyproject)
    after = _tool_section(pyproject.read_text(encoding="UTF-8"), comp.tool_section)

    version = TOOL_REGISTRY["pyproject-fmt"].version
    assert before == after, (
        f"pyproject-fmt {version} rewrites [{comp.tool_section}] after it is merged "
        f"from {comp.source_file}. Because this config is re-synced into "
        f"pyproject.toml on every push, it will ping-pong with format-pyproject. "
        f"Reformat repomatic/data/{comp.source_file} to match pyproject-fmt's output."
    )


@pytest.mark.once
def test_pyproject_fmt_tool_order_matches_the_pinned_formatter(tmp_path: Path) -> None:
    """`PYPROJECT_FMT_TOOL_ORDER` sorts `[tool.*]` the way the pinned formatter does.

    One table per name, written in reverse between two tables the list does not
    name, must come back in the order of the list, followed by the two others
    in the order the file wrote them. A name that a newer `pyproject-fmt` adds
    to its order escapes this test, since no table here carries it.

    Marked `once` and skipped offline, like
    `test_ongoing_sync_template_survives_pyproject_fmt`.
    """
    names = ["orchard", *reversed(PYPROJECT_FMT_TOOL_ORDER), "basket"]
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        BARE_PYPROJECT
        + "".join(
            # pyproject-fmt reads its own table, and refuses a key it does not
            # know there, so that table holds its default indent.
            f"\n[tool.{name}]\n"
            + ("indent = 2\n" if name == "pyproject-fmt" else 'fruit = "apple"\n')
            for name in names
        ),
        encoding="UTF-8",
    )

    _format_with_pinned_pyproject_fmt(pyproject)

    order = list(tomlrt.loads(pyproject.read_text(encoding="UTF-8"))["tool"])
    assert order == [*PYPROJECT_FMT_TOOL_ORDER, "orchard", "basket"], (
        f"pyproject-fmt {TOOL_REGISTRY['pyproject-fmt'].version} sorts [tool.*]"
        " differently. Copy the `tool.` entries of TABLE_ORDER in its"
        " pyproject-fmt/rust/src/global.rs into PYPROJECT_FMT_TOOL_ORDER."
    )


@pytest.mark.once
def test_pyproject_fmt_keeps_each_seeded_section_in_place(tmp_path: Path) -> None:
    """The pinned formatter moves no `[tool.*]` table after `init` seeds one.

    The baseline holds every bundled section and one table the formatter does
    not rank, formatted once. Each case drops one section from it and seeds the
    section back. Only the order of the `[tool]` tables is compared: a template
    the formatter rewrites inside its own table is the business of
    `test_ongoing_sync_template_survives_pyproject_fmt`.
    """
    content = BARE_PYPROJECT + '\n[tool.orchard]\nfruit = "apple"\n'
    for comp in TOOL_CONFIG_COMPONENTS.values():
        content = merge_tool_config(content, comp) or content
    baseline = tmp_path / "pyproject.toml"
    baseline.write_text(content, encoding="UTF-8")
    _format_with_pinned_pyproject_fmt(baseline)
    formatted = baseline.read_text(encoding="UTF-8")

    seeded_orders: dict[str, list[str]] = {}
    paths: dict[str, Path] = {}
    for comp in TOOL_CONFIG_COMPONENTS.values():
        doc = tomlrt.loads(formatted)
        del doc["tool"][comp.tool_name]
        seeded = merge_tool_config(tomlrt.dumps(doc), comp)
        assert seeded is not None
        paths[comp.name] = tmp_path / comp.name / "pyproject.toml"
        paths[comp.name].parent.mkdir()
        paths[comp.name].write_text(seeded, encoding="UTF-8")
        seeded_orders[comp.name] = list(tomlrt.loads(seeded)["tool"])

    _format_with_pinned_pyproject_fmt(*paths.values())

    moved = {
        name: order
        for name, path in paths.items()
        if (order := list(tomlrt.loads(path.read_text(encoding="UTF-8"))["tool"]))
        != seeded_orders[name]
    }
    assert not moved, (
        f"pyproject-fmt {TOOL_REGISTRY['pyproject-fmt'].version} moves a [tool.*]"
        f" table after init seeds these sections: {moved}."
    )


@pytest.mark.parametrize(
    "config_type",
    sorted(c.name for c in SyncMode.ONGOING.components()),
)
def test_ongoing_resync_preserves_local_string_style(
    config_type: str, tmp_path: Path
) -> None:
    """Re-syncing an adopted config must not restyle what the project wrote.

    The sibling `test_ongoing_sync_template_survives_pyproject_fmt` merges each
    template into an *empty* file, so it only ever sees the template's own text.
    The ping-pong this guards needs a **local addition**: iterating a tomlrt
    array yields decoded values rather than the nodes carrying their source
    lexeme, so rebuilding the array re-emits every item in tomlrt's style. A
    local `'base32 "[0-9a-z]{52}"'`, which pyproject-fmt writes as a literal
    string precisely because it contains a quote, came back as an escaped
    `"base32 \\"[0-9a-z]{52}\\""`. Same content, so `format-pyproject` rewrote it
    straight back, and the two unattended jobs opened pull requests undoing each
    other indefinitely.

    Offline by construction: it asserts the invariant that makes the file a
    fixed point rather than shelling out to pyproject-fmt to observe one.
    """
    comp = COMPONENTS_BY_NAME[config_type]
    assert isinstance(comp, ToolConfigComponent)

    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test-project"\nversion = "1.0.0"\n', encoding="UTF-8"
    )
    merged = init_config(config_type, pyproject)
    assert merged is not None

    # Splice a literal-quoted item into the first single-line array the template
    # defines. A template carrying none cannot regress this way.
    local = """'weather "[a-z]{3}"'"""
    spliced, count = re.subn(
        r"^(?P<key>[\w.-]+ = \[)(?P<body>[^\[\]\n]*)\]$",
        lambda m: f"{m['key']}{m['body'].rstrip()}, {local} ]",
        merged,
        count=1,
        flags=re.MULTILINE,
    )
    if not count:
        pytest.skip(f"{comp.source_file} defines no single-line array to graft into.")
    pyproject.write_text(spliced, encoding="UTF-8")
    before = _tool_section(spliced, comp.tool_section)

    resynced = init_config(config_type, pyproject)
    after = _tool_section(resynced or spliced, comp.tool_section)

    assert local in after, (
        f"Re-syncing [{comp.tool_section}] re-serialized a local array item, "
        f"turning {local} into something else. The project's own string style "
        f"must survive a re-sync, or format-pyproject and sync-repomatic will "
        f"each keep opening a pull request undoing the other's."
    )
    assert before == after


def _bumpversion_pyproject(*file_entries: str) -> str:
    """Render a pyproject whose `[tool.bumpversion]` carries *file_entries*.

    The table header is fixed across these tests; what each one is actually
    about is the `[[tool.bumpversion.files]]` entries it seeds, so only those
    appear at the call site.
    """
    header = (
        '[project]\nname = "test"\nversion = "1.0.0.dev0"\n\n'
        "[tool.bumpversion]\n"
        'current_version = "1.0.0.dev0"\n'
        "allow_dirty = true\n"
        'parse = "(?P<major>\\\\d+)"\n'
        'serialize = ["{major}"]\n\n'
    )
    return header + "".join(file_entries)


def test_replaces_old_changelog_pattern(tmp_path: Path) -> None:
    """Verify old changelog pattern without backticks is replaced by template."""
    content = (
        '[project]\nname = "test"\nversion = "1.0.0.dev0"\n\n'
        "[tool.bumpversion]\n"
        'current_version = "1.0.0.dev0"\n'
        "allow_dirty = true\n"
        "parse = '(?P<major>\\d+)'\n\n"
        "[[tool.bumpversion.files]]\n"
        'filename = "./changelog.md"\n'
        'search = "## [{current_version} (unreleased)]("\n'
        'replace = "## [{new_version} (unreleased)]("\n'
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    result = init_config("bumpversion", pyproject)

    assert result is not None
    # Template has backtick-escaped pattern.
    assert "## [`{current_version}` (unreleased)](" in result
    assert "## [`{new_version}` (unreleased)](" in result


def test_bumpversion_update_idempotent(tmp_path: Path) -> None:
    """Verify running update twice produces the same result."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_BUMPVERSION, encoding="UTF-8")

    # First run: should update.
    result1 = init_config("bumpversion", pyproject)
    assert result1 is not None
    pyproject.write_text(result1, encoding="UTF-8")

    # Second run: should be a no-op.
    result2 = init_config("bumpversion", pyproject)
    assert result2 is None


def test_bumpversion_update_valid_toml(tmp_path: Path) -> None:
    """Verify updated pyproject.toml is still valid TOML."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_BUMPVERSION, encoding="UTF-8")

    result = init_config("bumpversion", pyproject)

    assert result is not None
    parsed = tomlrt.loads(result)
    bv = parsed["tool"]["bumpversion"]
    assert "parse" in bv
    assert "serialize" in bv
    assert "parts" in bv
    assert "dev" in bv["parts"]


def test_sync_bumpversion_rewrites_only_the_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`sync-bumpversion` syncs the one section and writes nothing else.

    It merges the template straight into `pyproject.toml`: no other component
    runs, so no other file appears, and a second run reports no change.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "papaya"\nversion = "1.0.0"\n\n'
        '[tool.bumpversion]\ncurrent_version = "1.0.0"\n',
        encoding="UTF-8",
    )
    monkeypatch.chdir(tmp_path)
    before = {path.name for path in tmp_path.iterdir()}

    first = CliRunner().invoke(repomatic, ["sync-bumpversion"])

    assert first.exit_code == 0, first.output
    assert "Updated: pyproject.toml" in first.output
    assert {path.name for path in tmp_path.iterdir()} == before
    synced = tomlrt.loads(pyproject.read_text(encoding="UTF-8"))
    assert synced["tool"]["bumpversion"]["current_version"] == "1.0.0"
    assert synced["tool"]["bumpversion"]["files"]

    second = CliRunner().invoke(repomatic, ["sync-bumpversion"])

    assert second.exit_code == 0, second.output
    assert "bumpversion config is up to date." in second.output


def test_preserves_local_array_entries(tmp_path: Path) -> None:
    """Verify local [[tool.bumpversion.files]] entries survive ongoing sync."""
    content = _bumpversion_pyproject(
        "[[tool.bumpversion.files]]\n"
        'filename = "./pyproject.toml"\n'
        "search = 'version = \"{current_version}\"'\n"
        "replace = 'version = \"{new_version}\"'\n\n"
        "[[tool.bumpversion.files]]\n"
        'filename = "./readme.md"\n'
        "ignore_missing_version = true\n"
        'search = "raw.githubusercontent.com/test/main/"\n'
        'replace = "raw.githubusercontent.com/test/v{new_version}/"\n'
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    bv = COMPONENTS_BY_NAME["bumpversion"]
    assert isinstance(bv, ToolConfigComponent)
    result = _sync_tool_config(content, bv)

    assert result is not None
    parsed = tomlrt.loads(result)
    files_entries = parsed["tool"]["bumpversion"]["files"]
    # Local entry targeting readme.md must survive.
    readme_entries = [e for e in files_entries if e.get("filename") == "./readme.md"]
    assert len(readme_entries) == 1
    assert readme_entries[0]["search"] == "raw.githubusercontent.com/test/main/"
    assert readme_entries[0]["ignore_missing_version"] is True


def test_ongoing_sync_idempotent_with_local_entries(tmp_path: Path) -> None:
    """Verify ongoing sync with local entries is idempotent after first run."""
    content = _bumpversion_pyproject(
        "[[tool.bumpversion.files]]\n"
        'filename = "./readme.md"\n'
        "ignore_missing_version = true\n"
        'search = "example.com/main/"\n'
        'replace = "example.com/v{new_version}/"\n'
    )
    bv_comp = COMPONENTS_BY_NAME["bumpversion"]
    assert isinstance(bv_comp, ToolConfigComponent)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    # First run: updates template entries.
    result1 = _sync_tool_config(content, bv_comp)
    assert result1 is not None
    pyproject.write_text(result1, encoding="UTF-8")

    # Second run: should be a no-op.
    result2 = _sync_tool_config(result1, bv_comp)
    assert result2 is None


def test_ongoing_sync_no_duplicate_template_entries(tmp_path: Path) -> None:
    """Verify template entries are not duplicated when also present locally."""
    content = PYPROJECT_WITH_BUMPVERSION
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    result = init_config("bumpversion", pyproject)

    assert result is not None
    parsed = tomlrt.loads(result)
    files_entries = parsed["tool"]["bumpversion"]["files"]
    # The template's three pyproject.toml entries ([project] version, download
    # URL, nuitka file-/product-version). The fixture's unanchored [project]
    # entry shares the version slot and is superseded by the template, not added
    # as a fourth entry.
    pyproject_entries = [
        e for e in files_entries if e.get("filename") == "./pyproject.toml"
    ]
    assert len(pyproject_entries) == 3


def test_evolved_canonical_entry_superseded_not_duplicated(tmp_path: Path) -> None:
    """Verify a stale copy of a canonical entry is superseded, not duplicated.

    The [project] version entry gained a regex anchor (so it cannot bleed into
    `[tool.nuitka]`'s file-/product-version keys). A downstream repo still
    carrying the old unanchored form must converge on the single canonical
    anchored entry rather than ending up with both, which would break the bump.
    """
    content = _bumpversion_pyproject(
        "[[tool.bumpversion.files]]\n"
        'filename = "./pyproject.toml"\n'
        "search = 'version = \"{current_version}\"'\n"
        "replace = 'version = \"{new_version}\"'\n"
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    result = init_config("bumpversion", pyproject)

    assert result is not None
    files = tomlrt.loads(result)["tool"]["bumpversion"]["files"]
    version_entries = [
        e for e in files if e.get("replace") == 'version = "{new_version}"'
    ]
    assert len(version_entries) == 1
    # The survivor is the canonical anchored form, not the stale unanchored one.
    assert version_entries[0].get("regex") is True
    assert version_entries[0]["search"].startswith("(?m)")


def test_local_entries_preserved_via_update(tmp_path: Path) -> None:
    """Verify local array entries survive ongoing sync via dict comparison."""
    content = _bumpversion_pyproject(
        "[[tool.bumpversion.files]]\n"
        'filename = "./pyproject.toml"\n'
        "search = 'version = \"{current_version}\"'\n"
        "replace = 'version = \"{new_version}\"'\n\n"
        "[[tool.bumpversion.files]]\n"
        'filename = "./custom.txt"\n'
        'search = "x"\n'
        'replace = "y"\n'
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    bv = COMPONENTS_BY_NAME["bumpversion"]
    assert isinstance(bv, ToolConfigComponent)
    result = _sync_tool_config(content, bv)

    assert result is not None
    parsed = tomlrt.loads(result)
    files = parsed["tool"]["bumpversion"]["files"]
    custom = [e for e in files if e.get("filename") == "./custom.txt"]
    assert len(custom) == 1
    assert custom[0]["search"] == "x"


def test_local_entry_comments_preserved(tmp_path: Path) -> None:
    """Verify the comment above each local [[files]] entry survives ongoing sync.

    Regression test for the sync-bumpversion job stripping comments from
    downstream repos (e.g., click-extra#1595).

    ```{note}
    tomlrt reads the comments above a `[[tool.bumpversion.files]]` header as
    part of that entry. Each local entry keeps its own comment, the first one
    included.
    ```
    """
    content = _bumpversion_pyproject(
        "[[tool.bumpversion.files]]\n"
        'filename = "./pyproject.toml"\n'
        "search = 'version = \"{current_version}\"'\n"
        "replace = 'version = \"{new_version}\"'\n\n"
        "# Pin image URLs from main to the release tag.\n"
        "[[tool.bumpversion.files]]\n"
        'filename = "./readme.md"\n'
        "ignore_missing_version = true\n"
        'search = "raw.githubusercontent.com/test/main/"\n'
        'replace = "raw.githubusercontent.com/test/v{new_version}/"\n\n'
        "# Restore image URLs from the previous release tag back to main.\n"
        "[[tool.bumpversion.files]]\n"
        'filename = "./readme.md"\n'
        "ignore_missing_version = true\n"
        'search = "raw.githubusercontent.com/test/v{current_version}/"\n'
        'replace = "raw.githubusercontent.com/test/main/"\n'
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    bv = COMPONENTS_BY_NAME["bumpversion"]
    assert isinstance(bv, ToolConfigComponent)
    result = _sync_tool_config(content, bv)

    assert result is not None
    # Each local entry keeps the comment above its header.
    assert "# Pin image URLs from main to the release tag." in result
    assert "# Restore image URLs from the previous release tag back to main." in result
    # The local entries themselves must survive.
    assert 'search = "raw.githubusercontent.com/test/main/"' in result
    assert 'search = "raw.githubusercontent.com/test/v{current_version}/"' in result


def test_syncs_typos_identifiers_into_existing_section(tmp_path: Path) -> None:
    """Canonical identifiers merge into a pre-existing typos section.

    Regression test for the BOOTSTRAP footgun: a downstream repo carrying its
    own `[tool.typos]` never received the bundled proper-noun identifiers,
    because a BOOTSTRAP insert skipped the existing section and typos reads
    `[tool.typos]` natively (no bundled fallback at runtime).
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_TYPOS, encoding="UTF-8")

    result = init_config("typos", pyproject)

    assert result is not None
    identifiers = tomlrt.loads(result)["tool"]["typos"]["default"]["extend-identifiers"]
    # Compared against the bundled template so the misspelled canonical keys
    # never appear as literals here, where `fix-typos` would "correct" them.
    assert _canonical_typos_identifiers().items() <= identifiers.items()


def test_typos_preserves_local_inline_table_keys(tmp_path: Path) -> None:
    """Local keys inside a shared inline table survive alongside canonical ones."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_TYPOS, encoding="UTF-8")

    result = init_config("typos", pyproject)

    assert result is not None
    default = tomlrt.loads(result)["tool"]["typos"]["default"]
    # Local additions kept.
    assert default["extend-identifiers"]["getForecastForCity"] == "getForecastForCity"
    assert default["extend-words"]["monsoon"] == "monsoon"
    # Template entries present too.
    assert default["extend-words"]["astroid"] == "astroid"
    assert default["extend-ignore-re"]


def test_typos_appends_local_excludes_after_template_ones(tmp_path: Path) -> None:
    """A local `files.extend-exclude` entry survives after the canonical ones."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_TYPOS, encoding="UTF-8")

    result = init_config("typos", pyproject)

    assert result is not None
    files = tomlrt.loads(result)["tool"]["typos"]["files"]
    canonical = tomlrt.loads(get_data_content("typos.toml"))["files"]
    assert files["extend-exclude"] == [
        *canonical["extend-exclude"],
        "assets/Monokai Soda.terminal",
    ]
    assert files["ignore-hidden"] is False


def test_typos_canonical_value_wins_on_conflict(tmp_path: Path) -> None:
    """Canonical capitalization overrides a wrong local target on shared keys."""
    # Seed a canonical identifier with a wrong local target (the misspelled key
    # mapped to itself), derived from the template so no misspelled literal
    # appears in this file, then assert the canonical capitalization wins.
    key, canonical = next(
        (k, v) for k, v in _canonical_typos_identifiers().items() if k != v
    )
    content = f'[tool.typos.default.extend-identifiers]\n{key} = "{key}"\n'
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content, encoding="UTF-8")

    result = init_config("typos", pyproject)

    assert result is not None
    identifiers = tomlrt.loads(result)["tool"]["typos"]["default"]["extend-identifiers"]
    assert identifiers[key] == canonical


def test_typos_update_idempotent(tmp_path: Path) -> None:
    """The typos sync is a no-op on the second run."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_TYPOS, encoding="UTF-8")

    first = init_config("typos", pyproject)
    assert first is not None
    pyproject.write_text(first, encoding="UTF-8")

    assert init_config("typos", pyproject) is None


LOCAL_ARRAY_ITEMS_WITH_COMMENTS = """\
[tool.typos]
default.extend-ignore-re = [
  # Quoted from a storm forecast.
  "hail-warning",
  "rainbow",  # Seen after the rain.
]
"""
"""A local array lacking the canonical item, so the sync rebuilds it."""


def test_typos_carries_comments_on_local_array_items(tmp_path: Path) -> None:
    """A local `extend-ignore-re` item keeps its comments through a rebuild.

    A local array lacking a canonical item is rebuilt from the template, and
    each local item is appended to it as a decoded value: the comment block
    above the item and the comment after it have to be copied across.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(LOCAL_ARRAY_ITEMS_WITH_COMMENTS, encoding="UTF-8")

    result = init_config("typos", pyproject)

    assert result is not None
    ignore = tomlrt.loads(result)["tool"]["typos"]["default"]["extend-ignore-re"]
    canonical = tomlrt.loads(get_data_content("typos.toml"))["default"]
    offset = len(canonical["extend-ignore-re"])
    assert ignore == [*canonical["extend-ignore-re"], "hail-warning", "rainbow"]
    assert ignore.leading_block[offset] == ("Quoted from a storm forecast.",)
    assert ignore.comments[offset + 1] == "Seen after the rain."


def test_typos_rebuilt_array_uses_pyproject_fmt_indent(tmp_path: Path) -> None:
    """A rebuilt multi-line array is indented the way `pyproject-fmt` writes it.

    The rebuild starts from the template's single-line array. tomlrt breaks it
    into rows once a carried comment needs a line of its own, but at four
    spaces, which the `format-pyproject` job re-indents to two in a pull request
    of its own.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(LOCAL_ARRAY_ITEMS_WITH_COMMENTS, encoding="UTF-8")

    result = init_config("typos", pyproject)

    assert result is not None
    rows = result.split("default.extend-ignore-re = [\n", 1)[1].split("\n]", 1)[0]
    for row in rows.splitlines():
        assert row.startswith("  ") and not row[2].isspace(), row


LOCAL_KEYS_WITH_COMMENTS = """\
[tool.typos]
# Spelled the way the Lisbon office writes.
default.locale = "en-gb"  # Not the default "en".
# Kept out of the forecast pages.
check-filename = false  # Station codes read as typos.
"""
"""Local-only keys whose comments live in the layout of their parent table."""


def test_typos_carries_comments_on_local_keys(tmp_path: Path) -> None:
    """A local key keeps the comment above it and the comment after it.

    Both belong to the parent table's layout rather than to the value, so a
    key grafted onto the rebuilt section arrives without them unless they are
    copied across. That holds for a key inside a table the template also
    defines (`default`) and for one on the section itself.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(LOCAL_KEYS_WITH_COMMENTS, encoding="UTF-8")

    result = init_config("typos", pyproject)

    assert result is not None
    typos = tomlrt.loads(result)["tool"]["typos"]
    assert typos["default"]["locale"] == "en-gb"
    assert typos["default"].leading_block["locale"] == (
        "Spelled the way the Lisbon office writes.",
    )
    assert typos["default"].comments["locale"] == 'Not the default "en".'
    assert typos["check-filename"] is False
    assert typos.leading_block["check-filename"] == ("Kept out of the forecast pages.",)
    assert typos.comments["check-filename"] == "Station codes read as typos."


def test_typos_sync_ignores_the_spaces_before_a_comment(tmp_path: Path) -> None:
    """A synced section stays a fixpoint once `pyproject-fmt` respaces it.

    A carried end-of-line comment is written one space after its value, and
    `pyproject-fmt` moves it to two. The next sync must not read that as a
    change, or `sync-repomatic` and `format-pyproject` undo each other forever.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(LOCAL_KEYS_WITH_COMMENTS, encoding="UTF-8")
    synced = init_config("typos", pyproject)
    assert synced is not None
    assert 'default.locale = "en-gb" # Not the default "en".' in synced

    respaced = synced.replace(' # Not the default "en".', '  # Not the default "en".')
    assert respaced != synced
    pyproject.write_text(respaced, encoding="UTF-8")

    assert init_config("typos", pyproject) is None


def test_typos_merged_inline_tables_use_pyproject_fmt_spacing(tmp_path: Path) -> None:
    """Merged inline tables render `{ ... }`, matching pyproject-fmt.

    A compact `{...}` would be re-spaced by the `format-pyproject` autofix job,
    producing churn on every run.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_TYPOS, encoding="UTF-8")

    result = init_config("typos", pyproject)

    assert result is not None
    identifiers_line = next(
        line
        for line in result.splitlines()
        if line.startswith("default.extend-identifiers")
    )
    assert "= { " in identifiers_line
    assert identifiers_line.endswith(" }")


@pytest.mark.real_http
def test_typos_skips_svg_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A word split across two `<text>` runs survives a real `fix-typos` pass.

    A terminal capture renders each run of same-styled characters as one
    `<text>` element, so a word cut at a run boundary leaves a fragment the
    checker reads as a misspelling. Rewriting it in place doubles a letter and
    corrupts the picture, which `type.svg.check-file` prevents.

    The plain-text control proves the dictionary still carries the fragment, so
    the SVG half cannot pass for the wrong reason once typos drops the entry.
    """
    skip_unless_tool_runs("typos")

    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(PYPROJECT_WITH_TYPOS, encoding="UTF-8")
    merged = init_config("typos", pyproject)
    assert merged is not None
    pyproject.write_text(merged, encoding="UTF-8")

    # Cut at runtime so the fragment never appears as a literal here, where
    # `fix-typos` would "correct" it.
    word = "Style"
    split = f"<text>{word[:-1]}</text><text>{word[-1]}</text>"
    joined = f"<text>{word}</text><text>{word[-1]}</text>"
    capture = tmp_path / "capture.svg"
    capture.write_text(split, encoding="UTF-8")
    control = tmp_path / "control.txt"
    control.write_text(split, encoding="UTF-8")

    monkeypatch.chdir(tmp_path)
    run_tool("typos", extra_args=("capture.svg", "control.txt"))

    assert capture.read_text(encoding="UTF-8") == split
    assert control.read_text(encoding="UTF-8") == joined


# --- Init exclusion tests ---


def test_init_default_excludes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify default exclude skips agents, labels, and skills."""
    write_project(tmp_path, monkeypatch)

    result = run_init_here(tmp_path)

    created_set = set(result.created)
    # Agents, labels, plugin, and skills are excluded by default.
    assert "labels.toml" not in created_set
    for _, rel_path in (
        (e.source, e.target) for e in COMPONENTS_BY_NAME["subagents"].files
    ):
        assert rel_path not in created_set
    for _, rel_path in (
        (e.source, e.target) for e in COMPONENTS_BY_NAME["skills"].files
    ):
        assert rel_path not in created_set

    # Other default components should still be created.
    assert "changelog.md" in created_set

    assert result.excluded == ["labels", "plugin", "skills", "subagents"]


def test_init_respects_exclude_components(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify exclude config skips listed components."""
    write_project(tmp_path, monkeypatch, 'exclude = ["skills", "labels"]\n')

    result = run_init_here(tmp_path)

    created_set = set(result.created)
    # Labels and skill files should not be created.
    assert "labels.toml" not in created_set
    for _, rel_path in (
        (e.source, e.target) for e in COMPONENTS_BY_NAME["skills"].files
    ):
        assert rel_path not in created_set

    # Other default components should still be created.
    assert "changelog.md" in created_set

    assert result.excluded == ["labels", "plugin", "skills", "subagents"]


def test_init_respects_exclude_workflow_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify exclude config with workflow file entries skips those workflows."""
    write_project(
        tmp_path,
        monkeypatch,
        'exclude = ["workflows/debug.yaml", "workflows/docs.yaml"]\n',
    )

    result = run_init_here(tmp_path)

    created_set = set(result.created)
    # Excluded workflows should not be created.
    assert ".github/workflows/debug.yaml" not in created_set
    assert ".github/workflows/docs.yaml" not in created_set

    # Other workflows should still be created.
    assert ".github/workflows/lint.yaml" in created_set
    assert ".github/workflows/release.yaml" in created_set


def test_init_respects_exclude_skill_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify exclude config with skill file entries skips those skills."""
    write_project(
        tmp_path,
        monkeypatch,
        'include = ["skills"]\n'
        'exclude = ["skills/upstream-audit", "skills/repomatic-topics"]\n',
    )

    result = run_init_here(tmp_path)

    created_set = set(result.created)
    # Excluded skills should not be created.
    assert ".claude/skills/upstream-audit/SKILL.md" not in created_set
    assert ".claude/skills/repomatic-topics/SKILL.md" not in created_set

    # Other skills should still be created.
    assert ".claude/skills/repomatic-init/SKILL.md" in created_set


def test_init_changelog_excluded_for_awesome_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify changelog.md is not created for awesome-* repos."""
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/awesome-python")

    assert not (tmp_path / "changelog.md").exists()
    assert "changelog.md" not in result.created


def test_init_changelog_excluded_existing_for_awesome_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify existing changelog.md is flagged as excluded for awesome-* repos."""
    changelog = tmp_path / "changelog.md"
    changelog.write_text("# Changelog\n", encoding="UTF-8")
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/awesome-python")

    assert "changelog.md" in result.excluded_existing


def test_init_flags_no_scope_excluded_file_in_the_source_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The upstream source checkout never flags an out-of-scope file as excluded."""
    changelog = tmp_path / "changelog.md"
    changelog.write_text("# Changelog\n", encoding="UTF-8")
    package = tmp_path / "repomatic"
    (package / "data").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="UTF-8")
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/awesome-python")

    assert "changelog.md" not in result.excluded_existing


def test_init_flags_a_scope_excluded_changelog_at_its_configured_location(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """An out-of-scope changelog is looked for where the config puts it."""
    (tmp_path / "pyproject.toml").write_text(
        '[tool.repomatic]\nchangelog.location = "./docs/history.md"\n',
        encoding="UTF-8",
    )
    history = tmp_path / "docs" / "history.md"
    history.parent.mkdir()
    history.write_text("# Changelog\n", encoding="UTF-8")
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/awesome-python")

    assert "docs/history.md" in result.excluded_existing
    assert "changelog.md" not in result.excluded_existing


@pytest.mark.parametrize(
    "repo_slug",
    [
        pytest.param("user/some-project", id="non-awesome"),
        pytest.param("user/awesome-python", id="awesome"),
    ],
)
def test_include_config_includes_all_skill_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo_slug: str
):
    """Config ``include = ["skills"]`` produces all skills regardless of repo type."""
    write_project(tmp_path, monkeypatch, 'include = ["skills"]\n')

    result = run_init_here(tmp_path, repo_slug=repo_slug)

    created_set = set(result.created)
    assert ".claude/skills/awesome-triage/SKILL.md" in created_set
    assert ".claude/skills/translation-sync/SKILL.md" in created_set
    assert ".claude/skills/repomatic-init/SKILL.md" in created_set


def test_explicit_component_bypasses_scope_exclusion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Explicit component request overrides scope exclusion.

    ``repomatic init changelog`` in an awesome repo should produce
    ``changelog.md`` even though the component has ``scope=PACKAGE_ONLY`` and
    awesome repos build no distributable. Scope exclusions only apply during
    bare ``repomatic init`` (no explicit components).
    """
    monkeypatch.chdir(tmp_path)

    result = run_init_here(
        tmp_path, components=["changelog"], repo_slug="user/awesome-billing"
    )

    assert "changelog.md" in set(result.created)


def test_named_component_spares_the_slug_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A named component resolves no repository slug it was not given.

    The lookup can call `gh`. Scope does not apply to a named component, and an
    awesome-template orphan that matches only through the slug waits for the
    next bare run.
    """
    monkeypatch.chdir(tmp_path)

    class _NoSlugLookup:
        @property
        def repo_slug(self) -> str:
            raise AssertionError("init looked the repository slug up")

    monkeypatch.setattr(init_run, "Metadata", _NoSlugLookup)

    result = run_init_here(tmp_path, components=["labels"])

    assert result.created


def test_include_config_bypasses_scope_exclusion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Config ``include`` bypasses scope exclusions, like CLI explicit naming.

    ``changelog`` is scoped ``PACKAGE_ONLY``. In an awesome repo, which builds
    no distributable, it would normally be scope-excluded. ``include`` brings it
    back.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[tool.repomatic]\ninclude = ["changelog"]\n',
        encoding="UTF-8",
    )
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/awesome-billing")

    assert "changelog.md" in set(result.created)


def test_include_bypasses_scope_for_tool_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Include bypasses scope for a ``ToolConfigComponent``.

    Lychee is ``AWESOME_ONLY``. In a non-awesome repo it would normally
    be scope-excluded. With ``include``, the scope bypass falls through
    to config-key and file-level checks, then the tool config is merged
    into ``pyproject.toml``.
    """
    pyproject = write_project(tmp_path, monkeypatch, 'include = ["lychee"]\n')

    result = run_init_here(tmp_path, repo_slug="user/some-project")

    assert "pyproject.toml" in result.updated
    content = pyproject.read_text(encoding="UTF-8")
    assert "[tool.lychee]" in content


def test_bare_init_applies_scope_exclusion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Bare init without ``include`` or CLI components applies scope exclusions."""
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/awesome-billing")

    created_set = set(result.created)
    # Scoped component and workflow files are scope-excluded in awesome repos.
    assert "changelog.md" not in created_set
    assert ".github/workflows/changelog.yaml" not in created_set
    assert ".github/workflows/debug.yaml" not in created_set
    assert ".github/workflows/release.yaml" not in created_set
    # Non-scoped workflows are still created.
    assert ".github/workflows/lint.yaml" in created_set


def _scoped_targets(scope: RepoScope) -> set[str]:
    """Collect every output path the registry gates behind *scope*.

    Covers both granularities: a component whose own ``scope`` matches (all of
    its files ride along) and an individual ``FileEntry`` that opts in.
    """
    targets: set[str] = set()
    for comp in COMPONENTS:
        comp_matches = comp.scope is scope
        if comp_matches and isinstance(comp, GeneratedComponent) and comp.target:
            targets.add(comp.target)
        for entry in comp.files:
            if comp_matches or entry.scope is scope:
                targets.add(entry.target)
    return targets


def test_virtual_project_init_drops_exactly_the_release_lane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A uv virtual project loses the release lane and keeps everything else.

    Conformance test for the ``PYTHON_ONLY``/``PACKAGE_ONLY`` split. Rather
    than naming the affected files (which would go stale the moment an entry
    moves between the two scopes), it inits the same repository twice, once as
    a distributable package and once as a virtual project, and asserts the
    difference is *exactly* the registry's ``PACKAGE_ONLY`` population.

    That pins both directions at once: nothing from the release lane survives
    into a repo that can never publish, and no ``PYTHON_ONLY`` entry gets
    dragged out with it. A virtual project still locks dependencies and runs
    tests, so over-narrowing is as much a bug as under-narrowing.
    """
    pep621 = '[project]\nname = "melon-stand"\nversion = "0.1.0"\n'
    created = {}
    for label, extra in (
        ("package", ""),
        ("virtual", "\n[tool.uv]\npackage = false\n"),
    ):
        target_dir = tmp_path / label
        target_dir.mkdir()
        (target_dir / "pyproject.toml").write_text(pep621 + extra, encoding="UTF-8")
        monkeypatch.chdir(target_dir)
        result = run_init(
            output_dir=target_dir,
            repo_slug="user/melon-stand",
            config=load_repomatic_config(),
        )
        created[label] = set(result.created)

    package_only = _scoped_targets(RepoScope.PACKAGE_ONLY)
    # Guard against the enumeration silently going empty and passing by default.
    assert package_only

    assert created["package"] - created["virtual"] == package_only
    assert created["virtual"] - created["package"] == set()


def test_file_level_include_bypasses_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """File-level ``include`` entry bypasses scope for that specific file only."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[tool.repomatic]\ninclude = ["workflows/changelog.yaml"]\n',
        encoding="UTF-8",
    )
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/awesome-billing")

    created_set = set(result.created)
    # changelog.yaml (PYTHON_ONLY) included via file-level include.
    assert ".github/workflows/changelog.yaml" in created_set
    # Other PYTHON_ONLY workflows remain scope-excluded.
    assert ".github/workflows/debug.yaml" not in created_set
    assert ".github/workflows/release.yaml" not in created_set


def test_file_level_include_implies_parent_component(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """File-level ``include`` implicitly selects the parent component.

    ``include = ["skills/awesome-triage"]`` should select the skills
    component (which is default-excluded) and bypass scope for that
    specific file, without bypassing scope for other AWESOME_ONLY files.
    """
    write_project(tmp_path, monkeypatch, 'include = ["skills/awesome-triage"]\n')

    result = run_init_here(tmp_path, repo_slug="user/some-project")

    created_set = set(result.created)
    # awesome-triage created: parent component implicitly selected, scope bypassed.
    assert ".claude/skills/awesome-triage/SKILL.md" in created_set
    # Other non-scoped skills also created (component is fully selected).
    assert ".claude/skills/repomatic-init/SKILL.md" in created_set
    # translation-sync is AWESOME_ONLY and NOT in include: still scope-excluded.
    assert ".claude/skills/translation-sync/SKILL.md" not in created_set


def test_exclude_overrides_include_scope_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Explicit ``exclude`` entries take precedence over ``include`` scope bypass."""
    write_project(
        tmp_path,
        monkeypatch,
        'include = ["skills"]\nexclude = ["skills/awesome-triage"]\n',
    )

    result = run_init_here(tmp_path, repo_slug="user/some-project")

    created_set = set(result.created)
    # awesome-triage excluded by explicit exclude despite include scope bypass.
    assert ".claude/skills/awesome-triage/SKILL.md" not in created_set
    # Other awesome-only skills are included (scope bypassed by include).
    assert ".claude/skills/translation-sync/SKILL.md" in created_set
    assert ".claude/skills/repomatic-init/SKILL.md" in created_set


def test_package_scoped_component_excluded_in_non_python_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A `PACKAGE_ONLY` component is skipped when the repo is not a Python project.

    Reproduces the scenario where a non-Python repository (like a dotfiles
    project) carries a `pyproject.toml` solely for `[tool.*]` configuration.
    It publishes no release, so it gets no `changelog.md`.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.repomatic]\n", encoding="UTF-8")
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/dotfiles")

    assert "changelog.md" not in set(result.created)


def test_explicit_component_bypasses_package_only_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Explicit CLI naming bypasses `RepoScope.PACKAGE_ONLY`.

    When the caller explicitly asks for `changelog`, the component is
    materialized regardless of repo type, matching the existing scope-bypass
    semantics for awesome-only components.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.repomatic]\n", encoding="UTF-8")
    monkeypatch.chdir(tmp_path)

    result = run_init_here(
        tmp_path, components=["changelog"], repo_slug="user/dotfiles"
    )

    assert "changelog.md" in set(result.created)


def test_include_config_bypasses_package_only_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """`[tool.repomatic] include` bypasses `RepoScope.PACKAGE_ONLY`."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[tool.repomatic]\ninclude = ["changelog"]\n',
        encoding="UTF-8",
    )
    monkeypatch.chdir(tmp_path)

    result = run_init_here(tmp_path, repo_slug="user/dotfiles")

    assert "changelog.md" in set(result.created)


def test_init_respects_exclude_label_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify exclude config with label file entries skips those label files."""
    write_project(tmp_path, monkeypatch, 'exclude = ["labels/labels.toml"]\n')

    # `labels` is ephemeral, so only naming it explicitly writes it out. This
    # is the path `sync-labels` takes to stage definitions for labelmaker.
    result = run_init_here(tmp_path, components=("labels",))

    assert "labels.toml" not in set(result.created)


def test_init_mixed_exclude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify exclude with both component and file entries."""
    write_project(
        tmp_path,
        monkeypatch,
        'include = ["skills"]\n'
        'exclude = ["workflows/debug.yaml", "skills/upstream-audit"]\n',
    )

    result = run_init_here(tmp_path)

    created_set = set(result.created)
    assert "labels.toml" not in created_set
    assert ".github/workflows/debug.yaml" not in created_set
    assert ".claude/skills/upstream-audit/SKILL.md" not in created_set

    # Non-excluded items should be created.
    assert ".github/workflows/lint.yaml" in created_set
    assert ".claude/skills/repomatic-init/SKILL.md" in created_set


@pytest.mark.parametrize(
    ("before", "components", "after", "slugs", "path", "reported"),
    (
        # The labeller jobs stage label files by naming their component, and a
        # bare init leaves that component out.
        pytest.param(
            "",
            ("labels",),
            None,
            (None, None),
            "labels.toml",
            "labels.toml",
            id="staged-labels",
        ),
        pytest.param(
            'include = ["skills"]\n',
            (),
            'include = ["skills"]\nexclude = ["skills/awesome-triage"]\n',
            ("user/awesome-list", "user/awesome-list"),
            ".claude/skills/awesome-triage/SKILL.md",
            ".claude/skills/awesome-triage",
            id="excluded-skill",
        ),
        # Without an `include` covering skills, scope exclusions apply again.
        pytest.param(
            'include = ["skills"]\n',
            (),
            "",
            ("user/awesome-list", "user/regular-project"),
            ".claude/skills/awesome-triage/SKILL.md",
            ".claude/skills/awesome-triage",
            id="out-of-scope-skill",
        ),
        pytest.param(
            'include = ["subagents"]\nsubagents.location = "./custom/agents/"\n',
            (),
            'include = ["subagents"]\n'
            'exclude = ["subagents/grunt-qa"]\n'
            'subagents.location = "./custom/agents/"\n',
            (None, None),
            "custom/agents/grunt-qa.md",
            "custom/agents/grunt-qa.md",
            id="excluded-agent-custom-location",
        ),
        pytest.param(
            'include = ["skills"]\nskills.location = "./custom/skills/"\n',
            (),
            'include = ["skills"]\n'
            'exclude = ["skills/awesome-triage"]\n'
            'skills.location = "./custom/skills/"\n',
            ("user/awesome-list", "user/awesome-list"),
            "custom/skills/awesome-triage/SKILL.md",
            "custom/skills/awesome-triage",
            id="excluded-skill-custom-location",
        ),
    ),
)
def test_init_reports_excluded_files_left_on_disk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    before,
    components,
    after,
    slugs,
    path,
    reported,
):
    """A file `init` stops managing is reported, and stays until deleted."""
    write_project(tmp_path, monkeypatch, before)
    first = run_init_here(tmp_path, components=components, repo_slug=slugs[0])
    target = tmp_path / path
    assert target.exists()
    assert reported not in first.excluded_existing

    if after is not None:
        write_project(tmp_path, monkeypatch, after)
    result = run_init_here(tmp_path, repo_slug=slugs[1])

    # Deletion takes --delete-excluded.
    assert target.exists()
    assert reported in result.excluded_existing


@pytest.mark.parametrize(
    ("component", "field", "default_dir", "leaf"),
    [
        pytest.param("skills", "skills_location", ".claude/skills", "papaya/SKILL.md"),
        pytest.param("subagents", "subagents_location", ".claude/agents", "papaya.md"),
    ],
)
@pytest.mark.parametrize(
    ("location", "expected_dir"),
    [
        pytest.param("./.claude/{leaf_dir}/", None, id="default"),
        pytest.param(".claude/{leaf_dir}/", None, id="default-no-dot-slash"),
        pytest.param("./custom/", "custom", id="custom"),
        pytest.param("custom/dir/", "custom/dir", id="custom-nested"),
        pytest.param("./.hidden/{leaf_dir}/", ".hidden/{leaf_dir}", id="hidden-dir"),
    ],
)
def test_resolve_target(component, field, default_dir, leaf, location, expected_dir):
    """A declared target is rebased onto the configured location.

    `removeprefix` (not `strip`) normalizes the `./` the config default carries,
    so a location that is itself a hidden directory keeps its leading dot.
    """
    leaf_dir = default_dir.rsplit("/", 1)[-1]
    location = location.format(leaf_dir=leaf_dir)
    expected_prefix = (
        default_dir if expected_dir is None else expected_dir.format(leaf_dir=leaf_dir)
    )
    config = Config(**{field: location})
    comp = COMPONENTS_BY_NAME[component]
    assert (
        comp.resolve_target(f"{default_dir}/{leaf}", config)
        == f"{expected_prefix}/{leaf}"
    )


@pytest.mark.parametrize("component", ["skills", "subagents"])
def test_resolve_target_leaves_foreign_paths_alone(component):
    """A target outside the component's default location passes through."""
    comp = COMPONENTS_BY_NAME[component]
    config = Config(skills_location="./custom/", subagents_location="./custom/")
    assert comp.resolve_target("other/path.md", config) == "other/path.md"


@pytest.mark.parametrize("component", ["skills", "subagents", "workflows"])
def test_resolve_target_without_config_is_noop(component):
    """With no config there is nothing to rebase onto."""
    comp = COMPONENTS_BY_NAME[component]
    target = comp.files[0].target
    assert comp.resolve_target(target, None) == target


def test_resolve_target_ignores_components_with_fixed_location():
    """A component with no configurable location never rebases.

    `.github/workflows/` is GitHub's path, not one the user may move, so
    `workflows` declares no `location_field` and its targets are literal.
    """
    comp = COMPONENTS_BY_NAME["workflows"]
    config = Config(skills_location="./custom/", subagents_location="./custom/")
    assert comp.resolve_target(".github/workflows/autofix.yaml", config) == (
        ".github/workflows/autofix.yaml"
    )


@pytest.mark.parametrize(
    ("component", "location", "path", "default_path"),
    (
        (
            "skills",
            "./custom/skills/",
            "custom/skills/repomatic-init/SKILL.md",
            ".claude/skills/repomatic-init",
        ),
        (
            "subagents",
            "./custom/agents/",
            "custom/agents/grunt-qa.md",
            ".claude/agents/grunt-qa.md",
        ),
    ),
)
def test_init_custom_location(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    component,
    location,
    path,
    default_path,
):
    """A configured location receives the files, the default one stays empty."""
    write_project(
        tmp_path,
        monkeypatch,
        f'include = ["{component}"]\n{component}.location = "{location}"\n',
    )

    result = run_init_here(tmp_path)

    assert (tmp_path / path).exists()
    assert path in result.created
    assert not (tmp_path / default_path).exists()


def test_init_detects_disabled_opt_in_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify disabled opt-in workflows on disk are detected as excluded."""
    write_project(tmp_path, monkeypatch, "notification.unsubscribe = true\n")

    # Create the opt-in workflow while it's enabled.
    result = run_init_here(tmp_path)
    wf = tmp_path / ".github" / "workflows" / "unsubscribe.yaml"
    assert wf.exists()
    assert ".github/workflows/unsubscribe.yaml" not in result.excluded_existing

    # Disable the opt-in workflow and re-run.
    write_project(tmp_path, monkeypatch, "notification.unsubscribe = false\n")

    result = run_init_here(tmp_path)

    # File is detected as stale but not deleted.
    assert wf.exists()
    assert ".github/workflows/unsubscribe.yaml" in result.excluded_existing
    # Disabled opt-in workflows should not appear in "Excluded by config".
    assert "workflows/unsubscribe.yaml" not in result.excluded


def test_init_cli_delete_excluded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify --delete-excluded deletes excluded files and cleans empty dirs."""
    write_project(tmp_path, monkeypatch, 'include = ["skills"]\n')
    run_init_here(tmp_path, repo_slug="user/awesome-list")

    skill_file = tmp_path / ".claude" / "skills" / "awesome-triage" / "SKILL.md"
    assert skill_file.exists()

    # Exclude awesome-triage and re-run with --delete-excluded.
    write_project(
        tmp_path,
        monkeypatch,
        'include = ["skills"]\nexclude = ["skills/awesome-triage"]\n',
    )

    runner = CliRunner()
    cli_result = runner.invoke(
        repomatic,
        ["init", "--output-dir", str(tmp_path), "--delete-excluded"],
    )

    assert cli_result.exit_code == 0
    assert not skill_file.exists()
    # Empty parent directory should also be removed.
    assert not skill_file.parent.exists()
    assert "Deleted" in cli_result.output
    assert "excluded" in cli_result.output


def test_init_cli_no_delete_excluded_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify excluded files are reported but not deleted without --delete-excluded."""
    write_project(tmp_path, monkeypatch, 'include = ["skills"]\n')
    run_init_here(tmp_path, repo_slug="user/awesome-list")

    skill_file = tmp_path / ".claude" / "skills" / "awesome-triage" / "SKILL.md"
    assert skill_file.exists()

    # Exclude awesome-triage and re-run without --delete-excluded.
    write_project(
        tmp_path,
        monkeypatch,
        'include = ["skills"]\nexclude = ["skills/awesome-triage"]\n',
    )

    runner = CliRunner()
    cli_result = runner.invoke(
        repomatic,
        ["init", "--output-dir", str(tmp_path)],
    )

    assert cli_result.exit_code == 0
    # File is still on disk.
    assert skill_file.exists()
    assert "--delete-excluded" in cli_result.output


# --- Removed-asset (tombstone) tests ---


def test_removed_assets_sorted() -> None:
    """REMOVED_ASSETS is ordered by (component, target)."""
    keys = [(a.component, a.target) for a in REMOVED_ASSETS]
    assert keys == sorted(keys)


def test_removed_assets_no_collision_with_live_registry() -> None:
    """No tombstone may point at a path a live component still ships.

    Guards against re-adding an asset without dropping its tombstone, which
    would make ``init`` prune a file it just wrote.
    """
    live = {entry.target for comp in COMPONENTS for entry in comp.files}
    for asset in REMOVED_ASSETS:
        assert asset.target not in live, (
            f"{asset.target!r} is both tombstoned and live in the registry"
        )


@pytest.mark.parametrize("asset", REMOVED_ASSETS, ids=lambda a: a.target)
def test_removed_asset_metadata_valid(asset: RemovedAsset) -> None:
    """Each tombstone has a valid gate, a bare version, and a known component."""
    if asset.component == "workflows":
        # Fingerprint-gated by the `uses:` line, never content-hashed.
        assert asset.hashes == (), f"{asset.target} should be fingerprint-gated"
    else:
        # Content-gated: at least one 64-hex shipped-content hash.
        assert asset.hashes, f"{asset.target} has no shipped hashes"
        for digest in asset.hashes:
            assert re.fullmatch(r"[0-9a-f]{64}", digest), digest
    assert not asset.removed_in.startswith("v"), asset.removed_in
    # A tombstone added this cycle names the release the cycle prepares, which
    # the `.devN` version of the tree sorts before.
    released = Version(Version(__version__).base_version)
    assert Version(asset.removed_in) <= released, asset.removed_in
    # The component name drives the `RemovedAsset.locate` override, so a
    # typo would silently skip it. A dropped *whole* component (`codecov`) has
    # no live entry to name, and needs none: its target is a `.github/` path
    # GitHub fixes and no `[tool.repomatic] *.location` can relocate.
    assert asset.component in COMPONENTS_BY_NAME or asset.target.startswith(
        ".github/"
    ), f"{asset.component!r} is neither a live component nor a fixed .github/ path"
    # A skill ships as a folder, so its tombstone names that folder: without it
    # the folder outlives its SKILL.md and no later init can see it again. Every
    # other asset is a lone file in a directory it shares, which must never be
    # swept.
    if asset.component == "skills":
        assert asset.owned_dir == asset.target.removesuffix(f"/{SKILL_FILENAME}"), (
            f"{asset.target} does not declare the folder it owns"
        )
    else:
        assert not asset.owned_dir, f"{asset.target} is not shipped as a folder"


@pytest.mark.parametrize("asset", REMOVED_ASSETS, ids=lambda a: a.target)
def test_removed_asset_names_a_release_of_the_changelog(asset: RemovedAsset) -> None:
    """Each tombstone names a released version, or the release in preparation.

    A tombstone added during a cycle names the release the cycle prepares. A
    minor or major bump renames that release, and a version the tombstone
    still names then never ships. The archive holds the oldest releases.
    """
    releases = {
        version
        for source in ("changelog.md", "docs/changelog-archive.md")
        for version, _date in Changelog(
            (PROJECT_ROOT / source).read_text(encoding="UTF-8")
        ).extract_all_releases()
    }
    releases.add(Version(__version__).base_version)
    assert asset.removed_in in releases, (
        f"{asset.target} names {asset.removed_in}, which no changelog section releases."
    )


def test_detect_removed_assets_classifies_by_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``detect_removed_assets`` sorts orphans into prunable vs review by hash."""
    rel = ".claude/skills/gone/SKILL.md"
    content = "Old skill body.\n"
    digest = hashlib.sha256(content.encode("UTF-8")).hexdigest()
    asset = RemovedAsset("skills", rel, "1.0.0", (digest,), successor="moved on")
    monkeypatch.setattr("repomatic.init.removed_assets.REMOVED_ASSETS", (asset,))

    target = tmp_path / rel
    target.parent.mkdir(parents=True)

    # Absent on disk: neither list.
    assert detect_removed_assets(tmp_path, None) == ([], [])

    # Byte-identical to last-shipped: prunable.
    target.write_text(content, encoding="UTF-8")
    assert detect_removed_assets(tmp_path, None) == ([(rel, "moved on")], [])

    # Trailing-whitespace churn is normalized away: still prunable.
    target.write_text(content.rstrip() + "\n\n\n", encoding="UTF-8")
    assert detect_removed_assets(tmp_path, None) == ([(rel, "moved on")], [])

    # Real content change: review, never prunable.
    target.write_text(content + "local edit\n", encoding="UTF-8")
    assert detect_removed_assets(tmp_path, None) == ([], [(rel, "moved on")])


def test_detect_removed_assets_reverses_the_awesome_template_url_rewrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An awesome-template orphan names its repository, not the template.

    `init` rewrote the template URLs of the file when it wrote it, so its
    content matches what shipped only once they are turned back.
    """
    rel = ".github/pull_request_template.md"
    shipped = "Search https://github.com/kdeldycke/awesome-template/issues first.\n"
    asset = RemovedAsset(
        "awesome-template",
        rel,
        "1.0.0",
        (RemovedAsset.digest(shipped),),
        successor="moved on",
    )
    monkeypatch.setattr("repomatic.init.removed_assets.REMOVED_ASSETS", (asset,))
    target = tmp_path / rel
    target.parent.mkdir(parents=True)
    target.write_text(
        "Search https://github.com/fruit/awesome-papaya/issues first.\n",
        encoding="UTF-8",
    )

    awesome = RepoTraits(is_awesome=True)
    # Without the slug of the repository, the copy reads as edited.
    assert detect_removed_assets(tmp_path, None, None, awesome) == (
        [],
        [(rel, "moved on")],
    )
    # With it, the copy is the shipped one.
    assert detect_removed_assets(tmp_path, None, "fruit/awesome-papaya", awesome) == (
        [(rel, "moved on")],
        [],
    )


def test_detect_removed_assets_leaves_a_code_project_its_own_template(
    tmp_path: Path,
) -> None:
    """A pull request template that no awesome list wrote is the repository's own.

    Only an awesome list received the pull request template of
    `awesome-template`. In a code project, a file at that path that matches no
    shipped revision is neither reported nor deleted. The same file in an
    awesome list stays an edited copy, for review.
    """
    rel = ".github/pull_request_template.md"
    target = tmp_path / rel
    target.parent.mkdir(parents=True)
    target.write_text("## Recipe\n\nWhich fruit does it add?\n", encoding="UTF-8")

    code_project = RepoTraits(is_python=True, is_package=True)
    assert detect_removed_assets(tmp_path, None, "fruit/orchard", code_project) == (
        [],
        [],
    )
    awesome = RepoTraits(is_awesome=True)
    prunable, review = detect_removed_assets(
        tmp_path, None, "fruit/awesome-papaya", awesome
    )
    assert prunable == []
    assert [path for path, _successor in review] == [rel]


@pytest.mark.parametrize(
    "traits",
    (
        pytest.param(RepoTraits(is_python=True), id="code-project"),
        pytest.param(RepoTraits(is_awesome=True), id="awesome-list"),
    ),
)
def test_detect_removed_assets_prunes_a_shipped_copy_in_any_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, traits: RepoTraits
) -> None:
    """An exact copy of a shipped revision is prunable, in or out of scope."""
    rel = ".github/pull_request_template.md"
    shipped = "Suggest one fruit per issue.\n"
    asset = RemovedAsset(
        "awesome-template",
        rel,
        "1.0.0",
        (RemovedAsset.digest(shipped),),
        successor="moved on",
    )
    monkeypatch.setattr("repomatic.init.removed_assets.REMOVED_ASSETS", (asset,))
    target = tmp_path / rel
    target.parent.mkdir(parents=True)
    target.write_text(shipped, encoding="UTF-8")

    assert detect_removed_assets(tmp_path, None, None, traits) == (
        [(rel, "moved on")],
        [],
    )


def test_detect_removed_assets_prunes_an_empty_owned_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skill folder outliving its ``SKILL.md`` is an orphan nothing else sees."""
    skill_dir = ".claude/skills/gone"
    asset = RemovedAsset(
        "skills",
        f"{skill_dir}/{SKILL_FILENAME}",
        "1.0.0",
        ("0" * 64,),
        owned_dir=skill_dir,
        successor="moved on",
    )
    monkeypatch.setattr("repomatic.init.removed_assets.REMOVED_ASSETS", (asset,))

    # Neither the file nor its folder: nothing to report.
    assert detect_removed_assets(tmp_path, None) == ([], [])

    # The folder alone, empty: prunable, and reported as the folder.
    (tmp_path / skill_dir).mkdir(parents=True)
    assert detect_removed_assets(tmp_path, None) == ([(skill_dir, "moved on")], [])

    # Still carrying files: whatever they are, repomatic did not write them.
    (tmp_path / skill_dir / "scripts").mkdir()
    assert detect_removed_assets(tmp_path, None) == ([], [])


def _seed_orphan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str) -> Path:
    """Seed a minimal repo with a dropped-asset orphan and chdir into it."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "test"\nversion = "0.1.0"\n', encoding="UTF-8"
    )
    orphan = tmp_path / ".claude/skills/gone/SKILL.md"
    orphan.parent.mkdir(parents=True)
    orphan.write_text(content, encoding="UTF-8")
    monkeypatch.chdir(tmp_path)
    return orphan


def test_init_cli_prunes_unmodified_removed_asset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bare ``init`` deletes an unmodified orphan and its emptied parent dir."""
    content = "Old skill body.\n"
    digest = hashlib.sha256(content.encode("UTF-8")).hexdigest()
    monkeypatch.setattr(
        "repomatic.init.removed_assets.REMOVED_ASSETS",
        (RemovedAsset("skills", ".claude/skills/gone/SKILL.md", "1.0.0", (digest,)),),
    )
    orphan = _seed_orphan(tmp_path, monkeypatch, content)

    cli_result = CliRunner().invoke(repomatic, ["init", "--output-dir", str(tmp_path)])

    assert cli_result.exit_code == 0, cli_result.output
    assert not orphan.exists()
    assert not orphan.parent.exists()
    assert "Pruned" in cli_result.output


def test_init_cli_keeps_modified_removed_asset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A locally modified orphan is reported for review, never auto-deleted."""
    content = "Old skill body.\n"
    digest = hashlib.sha256(content.encode("UTF-8")).hexdigest()
    monkeypatch.setattr(
        "repomatic.init.removed_assets.REMOVED_ASSETS",
        (RemovedAsset("skills", ".claude/skills/gone/SKILL.md", "1.0.0", (digest,)),),
    )
    orphan = _seed_orphan(tmp_path, monkeypatch, content + "local edit\n")

    cli_result = CliRunner().invoke(repomatic, ["init", "--output-dir", str(tmp_path)])

    assert cli_result.exit_code == 0, cli_result.output
    assert orphan.exists()
    assert "Review manually" in cli_result.output


def test_init_cli_keep_removed_preserves_unmodified_orphan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--keep-removed`` reports an unmodified orphan but does not delete it."""
    content = "Old skill body.\n"
    digest = hashlib.sha256(content.encode("UTF-8")).hexdigest()
    monkeypatch.setattr(
        "repomatic.init.removed_assets.REMOVED_ASSETS",
        (RemovedAsset("skills", ".claude/skills/gone/SKILL.md", "1.0.0", (digest,)),),
    )
    orphan = _seed_orphan(tmp_path, monkeypatch, content)

    cli_result = CliRunner().invoke(
        repomatic, ["init", "--keep-removed", "--output-dir", str(tmp_path)]
    )

    assert cli_result.exit_code == 0, cli_result.output
    assert orphan.exists()
    assert "--keep-removed" in cli_result.output


def test_detect_removed_assets_matches_any_shipped_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy matching any released revision (not just the last) is prunable."""
    rel = ".claude/skills/gone/SKILL.md"
    old_content = "Version 1 body.\n"
    new_content = "Version 2 body.\n"
    hashes = tuple(
        hashlib.sha256(c.encode("UTF-8")).hexdigest()
        for c in (old_content, new_content)
    )
    monkeypatch.setattr(
        "repomatic.init.removed_assets.REMOVED_ASSETS",
        (RemovedAsset("skills", rel, "1.0.0", hashes),),
    )
    target = tmp_path / rel
    target.parent.mkdir(parents=True)

    # A downstream repo still on the older shipped revision is recognized.
    target.write_text(old_content, encoding="UTF-8")
    assert detect_removed_assets(tmp_path, None) == ([(rel, "")], [])

    # Content that never shipped is treated as a local modification.
    target.write_text("never shipped\n", encoding="UTF-8")
    assert detect_removed_assets(tmp_path, None) == ([], [(rel, "")])


@pytest.mark.parametrize(
    "variant",
    ["Melon rind.\n", "Melon rind.", "Melon rind.\n\n\n", "Melon rind.  \n"],
)
def test_removed_asset_digest_ignores_trailing_whitespace(variant: str):
    """The digest is the one of the normalized form `init` writes."""
    asset = RemovedAsset(
        "skills", "papaya", "1.0.0", (RemovedAsset.digest("Melon rind.\n"),)
    )
    assert asset.is_untouched(variant)
    assert not asset.is_untouched("Melon rind, edited.\n")


@pytest.mark.parametrize("asset", REMOVED_ASSETS, ids=lambda a: a.target)
def test_removed_assets_are_from_this_major_line_or_the_last(asset: RemovedAsset):
    """A tombstone older than the previous major release is pruned."""
    assert Version(asset.removed_in) >= Version("7.0.0"), asset.removed_in


def test_init_cli_delete_removed_modified_forces_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--delete-removed-modified`` deletes a locally modified orphan."""
    content = "Old skill body.\n"
    digest = hashlib.sha256(content.encode("UTF-8")).hexdigest()
    monkeypatch.setattr(
        "repomatic.init.removed_assets.REMOVED_ASSETS",
        (RemovedAsset("skills", ".claude/skills/gone/SKILL.md", "1.0.0", (digest,)),),
    )
    orphan = _seed_orphan(tmp_path, monkeypatch, content + "local edit\n")

    cli_result = CliRunner().invoke(
        repomatic, ["init", "--delete-removed-modified", "--output-dir", str(tmp_path)]
    )

    assert cli_result.exit_code == 0, cli_result.output
    assert not orphan.exists()
    assert "Force-deleted" in cli_result.output


def test_init_cli_keep_removed_and_force_are_exclusive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--keep-removed`` and ``--delete-removed-modified`` cannot combine."""
    monkeypatch.chdir(tmp_path)
    cli_result = CliRunner().invoke(
        repomatic,
        [
            "init",
            "--keep-removed",
            "--delete-removed-modified",
            "--output-dir",
            str(tmp_path),
        ],
    )

    assert cli_result.exit_code != 0
    assert "mutually exclusive" in cli_result.output


def test_deletion_policy_rejects_keeping_and_force_deleting():
    """The two orphan flags contradict each other."""
    with pytest.raises(ValueError, match="mutually exclusive"):
        DeletionPolicy(keep_removed=True, delete_removed_modified=True)


@pytest.mark.parametrize(
    "policy_field", [f.name for f in dataclasses.fields(DeletionPolicy)]
)
def test_deletion_policy_flags_are_init_options(policy_field: str):
    """Each policy field hands a child `init` an option `init` declares."""
    (flag,) = DeletionPolicy(**{policy_field: True}).flags()
    options = {opt for param in init_command.params for opt in param.opts}
    assert flag in options


@pytest.mark.parametrize(
    ("policy", "deleted"),
    [
        pytest.param(DeletionPolicy(), {ReportSection.REMOVED}, id="default"),
        pytest.param(
            DeletionPolicy(delete_unmodified=True),
            {ReportSection.REMOVED, ReportSection.UNMODIFIED, ReportSection.SUPERSEDED},
            id="unmodified",
        ),
        pytest.param(
            DeletionPolicy(
                delete_excluded=True,
                delete_unmodified=True,
                delete_removed_modified=True,
            ),
            set(ReportSection),
            id="all",
        ),
        pytest.param(DeletionPolicy(keep_removed=True), set(), id="none"),
    ],
)
def test_deletion_policy_deletes(policy: DeletionPolicy, deleted: set):
    """The policy deletes the untouched orphans unless told to keep them."""
    assert {s for s in ReportSection if policy.deletes(s)} == deleted


_REMOVED_WORKFLOW = ".github/workflows/papaya-harvest.yaml"
"""The target of the synthetic workflow tombstone the tests below seed."""


@pytest.fixture
def removed_workflow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seed `REMOVED_ASSETS` with one fingerprint-gated workflow tombstone."""
    monkeypatch.setattr(
        "repomatic.init.removed_assets.REMOVED_ASSETS",
        (
            RemovedAsset(
                "workflows",
                _REMOVED_WORKFLOW,
                "1.0.0",
                successor="merged into fruit-basket.yaml",
            ),
        ),
    )


def _thin_caller(slug: str = "kdeldycke/repomatic", extra: str = "") -> str:
    """A downstream thin-caller for the removed `papaya-harvest` workflow."""
    return (
        "---\n"
        "name: Papaya harvest\n"
        '"on":\n'
        "  pull_request:\n\n"
        "jobs:\n\n"
        "  papaya-harvest:\n"
        f"    uses: {slug}/.github/workflows/papaya-harvest.yaml@v4.24.6\n"
        "    secrets:\n"
        "      REPOMATIC_PAT: ${{ secrets.REPOMATIC_PAT }}\n"
        f"{extra}"
    )


def _write_removed_workflow(tmp_path: Path, content: str) -> Path:
    wf = tmp_path / _REMOVED_WORKFLOW
    wf.parent.mkdir(parents=True)
    wf.write_text(content, encoding="UTF-8")
    return wf


@pytest.mark.parametrize(
    "slug", ["kdeldycke/repomatic", "kdeldycke/repokit", "kdeldycke/workflows"]
)
def test_detect_prunes_thin_caller_any_slug(
    tmp_path: Path, slug: str, removed_workflow: None
) -> None:
    """A pure thin-caller for a removed workflow is prunable, whatever the era slug."""
    _write_removed_workflow(tmp_path, _thin_caller(slug))
    prunable, review = detect_removed_assets(tmp_path, None)
    assert (_REMOVED_WORKFLOW, "merged into fruit-basket.yaml") in prunable
    assert review == []


def test_detect_reviews_customized_thin_caller(
    tmp_path: Path, removed_workflow: None
) -> None:
    """A thin-caller the user extended with extra jobs is reported, never pruned."""
    extra = "  my-job:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n"
    _write_removed_workflow(tmp_path, _thin_caller(extra=extra))
    prunable, review = detect_removed_assets(tmp_path, None)
    assert (_REMOVED_WORKFLOW, "merged into fruit-basket.yaml") in review
    assert prunable == []


def test_detect_skips_unrelated_workflow(
    tmp_path: Path, removed_workflow: None
) -> None:
    """A user's own workflow that merely shares the name is left untouched."""
    _write_removed_workflow(
        tmp_path,
        '---\nname: Mine\n"on": pull_request\njobs:\n'
        "  labeller:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo mine\n",
    )
    prunable, review = detect_removed_assets(tmp_path, None)
    assert prunable == []
    assert review == []


def test_init_cli_prunes_orphaned_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, removed_workflow: None
) -> None:
    """Bare init deletes a pure thin-caller for a removed reusable workflow."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "test"\nversion = "0.1.0"\n', encoding="UTF-8"
    )
    wf = _write_removed_workflow(tmp_path, _thin_caller())
    monkeypatch.chdir(tmp_path)

    cli_result = CliRunner().invoke(repomatic, ["init", "--output-dir", str(tmp_path)])

    assert cli_result.exit_code == 0, cli_result.output
    assert not wf.exists()
    assert "Pruned" in cli_result.output


@pytest.mark.parametrize(
    "extra",
    (
        pytest.param("", id="untouched"),
        pytest.param(
            "  kiwi-job:\n    runs-on: ubuntu-26.04\n    steps:\n"
            "      - run: echo kiwi\n",
            id="edited",
        ),
    ),
)
def test_init_held_at_floor_deletes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pin_build,
    removed_workflow: None,
    extra: str,
) -> None:
    """Declining the pin declines every deletion of the report too.

    The running release decides what the report lists: here, a workflow it
    dropped, which the pinned release still ships. Deleted by a run that writes
    nothing, it comes back with the next `sync-repomatic` pull request.
    """
    write_project(tmp_path, monkeypatch)
    pin_build(version="7.4.1", sha="c" * 40)
    run_init_here(tmp_path, components=("workflows",), cooldown=False)
    orphan = tmp_path / _REMOVED_WORKFLOW
    orphan.write_text(_thin_caller(extra=extra), encoding="UTF-8")
    # `debug.sync` is off by default, so the run reports this file as excluded.
    excluded = tmp_path / ".github" / "workflows" / "debug.yaml"
    excluded.write_text("name: Debug\n", encoding="UTF-8")

    pin_build(version="7.4.2", candidates=_CLOCK_ROBUST_CANDIDATES)
    cli_result = CliRunner().invoke(
        repomatic,
        [
            "init",
            "workflows",
            "--delete-excluded",
            "--delete-unmodified",
            "--delete-removed-modified",
            "--output-dir",
            str(tmp_path),
        ],
    )

    assert cli_result.exit_code == 0, cli_result.output
    assert orphan.exists()
    assert excluded.exists()


@pytest.mark.once
def test_removed_reusable_workflows_are_tombstoned() -> None:
    """A reusable workflow dropped since the last release must be tombstoned.

    A workflow with a ``workflow_call`` trigger generates downstream
    thin-callers; removing it without a ``RemovedAsset`` leaves orphaned
    thin-callers. Skips when git history or release tags are unavailable.
    """
    repo_root = Path(__file__).resolve().parents[1]

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            encoding="UTF-8",
            cwd=repo_root,
            check=False,
        )

    tags_out = git("tag", "--list", "v*")
    if tags_out.returncode != 0 or not tags_out.stdout.split():
        pytest.skip("git tags unavailable")

    def version_key(tag: str) -> Version:
        try:
            return Version(tag.lstrip("v"))
        except InvalidVersion:
            return Version("0")

    prev = max(tags_out.stdout.split(), key=version_key)
    tree = git("ls-tree", "-r", prev, ".github/workflows/")
    if tree.returncode != 0:
        pytest.skip(f"cannot read tree at {prev}")

    old_reusable = set()
    for line in tree.stdout.splitlines():
        meta, _, path = line.partition("\t")
        parts = meta.split()
        if len(parts) != 3 or parts[1] != "blob":
            continue
        m = re.search(r"\.github/workflows/([^/]+\.ya?ml)$", path)
        if m and re.search(
            r"^\s*workflow_call:", git("cat-file", "-p", parts[2]).stdout, re.MULTILINE
        ):
            old_reusable.add(m.group(1))

    # "Currently shipped" reusable workflows: the registry's downstream file_ids
    # plus the release engine lanes. The lanes (RELEASE_ENGINE_WORKFLOWS) are
    # referenced by the generated release.yaml via `uses:` rather than carried as
    # registry file_ids (whose file_id is `release.yaml`), so without them they
    # would look "removed" the moment a release tag includes them.
    current_reusable = set(REUSABLE_WORKFLOWS) | set(RELEASE_ENGINE_WORKFLOWS)

    tombstoned = {
        a.target.rsplit("/", 1)[-1]
        for a in REMOVED_ASSETS
        if a.component == "workflows"
    }
    for name in sorted(old_reusable - current_reusable):
        assert name in tombstoned, (
            f"reusable workflow {name!r} present in {prev} but removed without a "
            f"RemovedAsset tombstone; add one to REMOVED_ASSETS"
        )


@pytest.mark.once
def test_removed_data_assets_are_tombstoned() -> None:
    """A skill/agent data file dropped since the last release must be tombstoned.

    Compares the downstream targets of the bundled skill/agent data files at the
    most recent release tag against what the registry ships now. A target
    written then but not now is a removed asset that must have a matching
    ``RemovedAsset`` entry, or ``init`` would leave orphans in downstream repos.
    A skill reads in both layouts it shipped in: a flat `skill-{id}.md`, and a
    `skills/{id}/SKILL.md` folder. Skips when git history or release tags are
    unavailable (shallow clone, no tags).
    """
    repo_root = Path(__file__).resolve().parents[1]

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            encoding="UTF-8",
            cwd=repo_root,
            check=False,
        )

    tags_out = git("tag", "--list", "v*")
    if tags_out.returncode != 0:
        pytest.skip("git unavailable")
    tags = [t for t in tags_out.stdout.split() if t]
    if not tags:
        pytest.skip("no release tags available")

    def version_key(tag: str) -> Version:
        try:
            return Version(tag.lstrip("v"))
        except InvalidVersion:
            return Version("0")

    prev = max(tags, key=version_key)
    old_tree = git("ls-tree", "-r", "--name-only", prev, "repomatic/data/")
    if old_tree.returncode != 0:
        pytest.skip(f"cannot read tree at {prev}")

    asset_re = re.compile(
        r"repomatic/data/(?:skill-(?P<flat>.+)\.md|skills/(?P<skill>[^/]+)/"
        rf"{re.escape(SKILL_FILENAME)}|agent-(?P<agent>.+)\.md)$"
    )
    old_targets = {}
    for line in old_tree.stdout.splitlines():
        if not (m := asset_re.match(line)):
            continue
        if m["agent"]:
            old_targets[_subagent_target(m["agent"])] = line
        else:
            old_targets[_skill_target(m["flat"] or m["skill"])] = line

    # What init currently writes downstream, which is what decides whether a
    # dropped bundled source actually orphans anything. Relocating a source
    # (a skill moving to its folder layout) keeps its target, so it orphans
    # nothing.
    shipped_targets = {
        f"{entry.target}/{SKILL_FILENAME}" if entry.tree else entry.target
        for name in ("skills", "subagents")
        for entry in COMPONENTS_BY_NAME[name].files
    }

    tombstoned = {a.target for a in REMOVED_ASSETS}
    for target in sorted(old_targets.keys() - shipped_targets):
        assert target in tombstoned, (
            f"{old_targets[target]!r} shipped in {prev} but was removed without a"
            f" RemovedAsset tombstone (expected target {target!r}); add one to"
            f" REMOVED_ASSETS"
        )


@pytest.mark.once
def test_shrinking_component_file_lists_are_tombstoned() -> None:
    """A target a component stopped shipping must carry a tombstone.

    The sibling tests above compare *sources* under `repomatic/data/`, which
    only catches a bundled file being deleted. A component can orphan a
    downstream file without deleting anything: dropping a `FileEntry` from its
    `files` tuple stops shipping that target while the source lives on (or
    goes, independently). `labels` did exactly that, shedding the two
    `.github/labeller-*.yaml` entries while `labels.toml` stayed.

    Nothing catches that on its own, because `detect_removed_assets` walks
    `REMOVED_ASSETS` alone: it never diffs a component's current tuple against
    what earlier versions wrote, so a shrunk tuple leaves a downstream orphan
    no later `init` will ever look at.

    Comparing target sets across the previous release closes it. Skips when
    git history or release tags are unavailable (shallow clone, no tags).

    ```{note}
    One-sided by construction: the previous registry is read as text, so the
    "shipped then" set covers only `FileEntry` literals carrying an explicit
    target, while "shipped now" is the fully built registry. A component whose
    entries are generated by a helper is therefore invisible on the old side.
    That direction is the safe one — it can only miss a drop, never invent
    one — but it does mean a green run here is not proof that no component
    shrank, only that no literal-target one did.
    ```
    """
    repo_root = Path(__file__).resolve().parents[1]

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            encoding="UTF-8",
            cwd=repo_root,
            check=False,
        )

    tags_out = git("tag", "--list", "v*")
    if tags_out.returncode != 0:
        pytest.skip("git unavailable")
    tags = [t for t in tags_out.stdout.split() if t]
    if not tags:
        pytest.skip("no release tags available")

    def version_key(tag: str) -> Version:
        try:
            return Version(tag.lstrip("v"))
        except InvalidVersion:
            return Version("0")

    prev = max(tags, key=version_key)
    old_source = git("show", f"{prev}:repomatic/components.py")
    if old_source.returncode != 0:
        pytest.skip(f"cannot read registry at {prev}")

    # Read the previous registry as text, not by importing it: an older module
    # need not import under the current dependency set, and every target is a
    # literal in the source either way.
    old_targets = set(
        re.findall(r'FileEntry\(\s*"[^"]+",\s*"([^"]+)"', old_source.stdout)
    )
    current_targets = {entry.target for comp in COMPONENTS for entry in comp.files}
    tombstoned = {a.target for a in REMOVED_ASSETS}

    for target in sorted(old_targets - current_targets - tombstoned):
        pytest.fail(
            f"{target!r} was shipped by a component in {prev} and no longer is, "
            f"without a RemovedAsset tombstone. Downstream repos that committed "
            f"it keep it forever: add one to REMOVED_ASSETS."
        )


# --- Local-edit check tests ---


_SKILL_TARGET = ".claude/skills/repomatic-topics/SKILL.md"
_AGENT_TARGET = ".claude/agents/grunt-qa.md"


def _wheel(members: dict[str, bytes]) -> bytes:
    """Zip *members*, keyed by path, into the bytes of a wheel."""
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


_PAPAYA_WHEEL = _wheel({"repomatic/data/skills/papaya/SKILL.md": b"Papaya skill."})


def _seed_copy(tmp_path: Path, target: str, text: str) -> None:
    """Write *text* as the repository's copy of a bundled file, byte for byte.

    `write_text` would turn each `\\n` into `\\r\\n` on Windows, so a test
    that wants CRLF line endings writes them itself.
    """
    path = tmp_path / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("UTF-8"))


def _pin_adopted(tmp_path: Path, version: str) -> None:
    """Pin the upstream release the repository adopted, in one thin caller."""
    _write_caller(tmp_path / ".github" / "workflows" / "lint.yaml", version, "b" * 40)


def _ship(monkeypatch: pytest.MonkeyPatch, texts: dict[str, str] | None) -> None:
    """Answer the read of the adopted release's wheel with *texts*."""
    monkeypatch.setattr(
        "repomatic.init.local_edits.shipped_files", lambda _pkg, _ver: texts
    )


def _refuse_wheel(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if the run reads the wheel of any release."""

    def refuse(_package: str, _version: str) -> dict[str, str] | None:
        raise AssertionError("The run read a wheel it did not need.")

    monkeypatch.setattr("repomatic.init.local_edits.shipped_files", refuse)


def _edit_warnings(warnings: list[str]) -> list[str]:
    """The warnings naming an overwritten local edit."""
    return [warning for warning in warnings if "Overwrote local edits" in warning]


def test_shipped_files_read_the_data_files_of_the_wheel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every text file under `data/` is read, keyed by its path there."""
    wheel = _wheel({
        "repomatic/data/skills/papaya/SKILL.md": b"Papaya skill.",
        "repomatic/data/agent-mango.md": b"Mango agent.   ",
        "repomatic/data/assets/kiwi.png": bytes([0xFF, 0xFE, 0x00]),
        "repomatic/__init__.py": b"Melon module.",
    })
    sha256 = hashlib.sha256(wheel).hexdigest()
    monkeypatch.setattr(
        "repomatic.init.local_edits.release_wheel",
        lambda _package, _version: ("https://files.example/papaya.whl", sha256),
    )
    monkeypatch.setattr("repomatic.init.local_edits.get_bytes", lambda _url: wheel)

    assert shipped_files("repomatic", "7.4.1") == {
        "skills/papaya/SKILL.md": "Papaya skill.",
        "agent-mango.md": "Mango agent.   ",
    }


@pytest.mark.parametrize(
    ("located", "body", "sha256"),
    (
        pytest.param(False, _PAPAYA_WHEEL, "", id="no-wheel"),
        pytest.param(True, None, "", id="download-fails"),
        pytest.param(True, _PAPAYA_WHEEL, "0" * 64, id="checksum-mismatch"),
        pytest.param(True, b"Not a zip archive.", "", id="not-a-zip"),
    ),
)
def test_shipped_files_none(
    monkeypatch: pytest.MonkeyPatch,
    located: bool,
    body: bytes | None,
    sha256: str,
) -> None:
    """A wheel that cannot be read leaves the shipped files unknown."""
    digest = sha256 or hashlib.sha256(body or b"").hexdigest()
    monkeypatch.setattr(
        "repomatic.init.local_edits.release_wheel",
        lambda _package, _version: (
            ("https://files.example/papaya.whl", digest) if located else None
        ),
    )

    def download(_url: str) -> bytes:
        if body is None:
            raise FetchError("The network is down.")
        return body

    monkeypatch.setattr("repomatic.init.local_edits.get_bytes", download)

    assert shipped_files("repomatic", "7.4.1") is None


@pytest.mark.parametrize(
    ("component", "target"),
    (
        ("skills/repomatic-topics", _SKILL_TARGET),
        ("subagents/grunt-qa", _AGENT_TARGET),
    ),
)
@pytest.mark.parametrize(
    ("copy", "edited"),
    (
        pytest.param("Shipped papaya.", False, id="shipped-copy"),
        pytest.param("Edited papaya.", True, id="local-edit"),
    ),
)
def test_init_warns_on_an_overwritten_local_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pin_build,
    component: str,
    target: str,
    copy: str,
    edited: bool,
) -> None:
    """A copy matching no file of the adopted release is named once overwritten."""
    pin_build("7.4.2")
    _pin_adopted(tmp_path, "7.4.1")
    # Under another path than the copy's: a match on the text is enough.
    _ship(monkeypatch, {"skills/papaya/SKILL.md": "Shipped papaya."})
    _seed_copy(tmp_path, target, copy)

    result = run_init(output_dir=tmp_path, components=(component,), config=Config())

    assert target in result.updated
    warnings = _edit_warnings(result.warnings)
    assert len(warnings) == int(edited)
    for warning in warnings:
        assert target in warning
        assert "`7.4.1`" in warning
    assert result.overwritten_edits == ([target] if edited else [])


@pytest.mark.parametrize("newline", ("\n", "\r\n"), ids=("lf", "crlf"))
def test_init_ignores_a_trailing_whitespace_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin_build, newline: str
) -> None:
    """A copy differing in trailing whitespace alone holds no local edit.

    Neither do its line endings: a Windows checkout with `core.autocrlf` holds
    the copy with CRLF line endings.
    """
    pin_build("7.4.2")
    _pin_adopted(tmp_path, "7.4.1")
    # Nothing shipped matches: only the normalization keeps the copy clean.
    _ship(monkeypatch, {})
    entry = COMPONENTS_BY_NAME["skills"].entry("repomatic-topics")
    assert entry is not None
    bundled = files("repomatic.data").joinpath(entry.source, SKILL_FILENAME)
    copy = bundled.read_text(encoding="UTF-8") + "   "
    _seed_copy(tmp_path, _SKILL_TARGET, copy.replace("\n", newline))

    result = run_init(
        output_dir=tmp_path, components=("skills/repomatic-topics",), config=Config()
    )

    assert _SKILL_TARGET in result.updated
    assert not _edit_warnings(result.warnings)


@pytest.mark.parametrize(
    ("component", "target", "source"),
    (
        ("skills/repomatic-topics", _SKILL_TARGET, "skills/repomatic-topics/SKILL.md"),
        ("subagents/grunt-qa", _AGENT_TARGET, "agent-grunt-qa.md"),
    ),
)
@pytest.mark.parametrize(
    ("first_line", "inserted", "base_path", "edited"),
    (
        pytest.param(None, False, None, False, id="edit-the-new-copy-holds"),
        pytest.param(None, True, None, True, id="edit-the-new-copy-lacks"),
        pytest.param("Kiwi line.\n", False, None, True, id="conflicting-edit"),
        pytest.param(
            None, False, "skills/papaya/SKILL.md", True, id="base-under-another-path"
        ),
    ),
)
@pytest.mark.parametrize("newline", ("\n", "\r\n"), ids=("lf", "crlf"))
def test_init_merges_local_edits_into_the_new_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pin_build,
    component: str,
    target: str,
    source: str,
    first_line: str | None,
    inserted: bool,
    base_path: str | None,
    edited: bool,
    newline: str,
) -> None:
    """A copy loses no edit when the new copy already holds each of them.

    The adopted release bundled a base that differs from the new copy on its
    third line and on its third line from the end. The local copy changes the
    third line to the one the new copy holds, or to another one. It can also
    gain a line in its middle. Its line endings are LF, or CRLF like on a
    Windows checkout with `core.autocrlf`, which is no edit.
    """
    pin_build("7.4.2")
    _pin_adopted(tmp_path, "7.4.1")
    new = files("repomatic.data").joinpath(source).read_text(encoding="UTF-8")
    lines = new.splitlines(keepends=True)
    base = lines.copy()
    base[2], base[-3] = "Papaya line.\n", "Mango line.\n"
    local = base.copy()
    local[2] = first_line or lines[2]
    if inserted:
        local.insert(len(lines) // 2, "Melon line.\n")
    _ship(monkeypatch, {base_path or source: "".join(base)})
    _seed_copy(tmp_path, target, "".join(local).replace("\n", newline))

    result = run_init(output_dir=tmp_path, components=(component,), config=Config())

    assert target in result.updated
    assert len(_edit_warnings(result.warnings)) == int(edited)
    assert result.overwritten_edits == ([target] if edited else [])


def test_init_checks_no_copy_without_a_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no upstream pin, nothing names the release a copy came from."""
    _refuse_wheel(monkeypatch)
    _seed_copy(tmp_path, _SKILL_TARGET, "Edited papaya.")

    result = run_init(
        output_dir=tmp_path, components=("skills/repomatic-topics",), config=Config()
    )

    assert _SKILL_TARGET in result.updated
    assert not _edit_warnings(result.warnings)


def test_init_at_the_running_release_reads_no_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin_build
) -> None:
    """The adopted release wrote the new copy itself: any other text is an edit."""
    pin_build("7.4.2")
    _pin_adopted(tmp_path, "7.4.2")
    _refuse_wheel(monkeypatch)
    _seed_copy(tmp_path, _SKILL_TARGET, "Edited papaya.")

    result = run_init(
        output_dir=tmp_path, components=("skills/repomatic-topics",), config=Config()
    )

    warnings = _edit_warnings(result.warnings)
    assert len(warnings) == 1
    assert _SKILL_TARGET in warnings[0]
    assert result.overwritten_edits == [_SKILL_TARGET]


def test_init_reports_an_unreadable_wheel_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin_build
) -> None:
    """A wheel PyPI cannot serve leaves every copy unchecked, said once."""
    pin_build("7.4.2")
    _pin_adopted(tmp_path, "7.4.1")
    _ship(monkeypatch, None)
    _seed_copy(tmp_path, _SKILL_TARGET, "Edited papaya.")
    _seed_copy(tmp_path, _AGENT_TARGET, "Edited mango.")

    result = run_init(
        output_dir=tmp_path,
        components=("skills/repomatic-topics", "subagents/grunt-qa"),
        config=Config(),
    )

    assert {_SKILL_TARGET, _AGENT_TARGET} <= set(result.updated)
    assert not _edit_warnings(result.warnings)
    # A copy nothing could check is unknown, not a lost edit.
    assert result.overwritten_edits == []
    unread = [warning for warning in result.warnings if "Could not read" in warning]
    assert len(unread) == 1
    assert "`7.4.1`" in unread[0]


def test_init_explicit_components_bypass_exclude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify explicit CLI components override exclusion."""
    write_project(
        tmp_path,
        monkeypatch,
        'exclude = ["labels", "skills", "changelog"]\n',
    )

    # Explicitly request excluded components.
    result = run_init_here(tmp_path, components=("labels", "changelog"))

    created_set = set(result.created)
    # Explicitly requested components should be created despite exclusion.
    assert "labels.toml" in created_set
    assert "changelog.md" in created_set

    # Exclusion list should be empty when explicit components given.
    assert result.excluded == []


@pytest.mark.parametrize(
    ("setting", "match"),
    (
        ('exclude = ["nonexistent-component"]\n', "Unknown exclude"),
        ('exclude = ["workflows/nonexistent.yaml"]\n', "Unknown file"),
        ('include = ["nonexistent-component"]\n', "Unknown include"),
    ),
)
def test_init_rejects_an_unknown_selector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting, match
):
    """An unknown component or file in `include` or `exclude` raises."""
    write_project(tmp_path, monkeypatch, setting)

    with pytest.raises(ValueError, match=match):
        run_init_here(tmp_path)


def test_init_include_overrides_default_exclusions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify include overrides default exclusions additively."""
    write_project(tmp_path, monkeypatch, 'include = ["subagents"]\n')

    result = run_init_here(tmp_path)

    created_set = set(result.created)
    # Agents included via include; labels, skills still excluded by default.
    for _, rel_path in (
        (e.source, e.target) for e in COMPONENTS_BY_NAME["subagents"].files
    ):
        assert rel_path in created_set
    for _, rel_path in (
        (e.source, e.target) for e in COMPONENTS_BY_NAME["skills"].files
    ):
        assert rel_path not in created_set
    assert "labels.toml" not in created_set
    assert result.excluded == ["labels", "plugin", "skills"]


def test_init_include_cannot_materialize_ephemeral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Verify `include` cannot opt a bare init into an ephemeral component."""
    write_project(tmp_path, monkeypatch, 'include = ["labels"]\n')

    result = run_init_here(tmp_path)

    assert "labels.toml" not in set(result.created)
    assert not (tmp_path / "labels.toml").exists()
    assert "labels" in result.excluded
    # The override is refused out loud, naming the way to write them out.
    assert "ephemeral component 'labels'" in caplog.text
    assert "repomatic init labels" in caplog.text


def test_init_explicit_selection_materializes_ephemeral(tmp_path: Path):
    """Verify naming an ephemeral component explicitly still writes its files."""
    result = run_init_here(tmp_path, components=("labels",))

    assert set(result.created) == {"labels.toml"}


def test_init_exclude_additive_to_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify user exclude is additive to default exclusions."""
    write_project(tmp_path, monkeypatch, 'exclude = ["workflows/debug.yaml"]\n')

    result = run_init_here(tmp_path)

    created_set = set(result.created)
    # Default exclusions (labels, skills) still apply.
    assert "labels.toml" not in created_set
    for _, rel_path in (
        (e.source, e.target) for e in COMPONENTS_BY_NAME["skills"].files
    ):
        assert rel_path not in created_set
    # User exclude is additive.
    assert ".github/workflows/debug.yaml" not in created_set
    assert "labels" in result.excluded
    assert "skills" in result.excluded
    assert "workflows/debug.yaml" in result.excluded


# --- Data file registry and exclude validation tests ---


def test_every_data_file_is_registered() -> None:
    """Every top-level file of `repomatic/data/` belongs to something.

    A component source, a tool config template, a tool-runner default, or a
    runtime fragment: see {func}`registered_data_files`. A bundled file nothing
    claims ships in every wheel for no reader.
    """
    data_dir = files("repomatic.data")
    with as_file(data_dir) as data_path:
        on_disk = {
            p.name
            for p in Path(data_path).iterdir()
            if not p.name.startswith((".", "__")) and not p.is_dir()
        }

    unregistered = on_disk - set(registered_data_files())
    assert not unregistered, f"Data files nothing claims: {sorted(unregistered)}"


def bundled_configurations() -> list[str]:
    """File names of every tool configuration the package ships.

    The templates `repomatic init` merges into a repository, and the defaults the
    tool runner reads when a repository declares no configuration of its own.
    Sorted, because `pytest-xdist` aborts a run whose workers disagree on the
    order of the test IDs.
    """
    templates = {
        comp.source_file for comp in COMPONENTS if isinstance(comp, ToolConfigComponent)
    }
    defaults = {
        spec.default_config for spec in TOOL_REGISTRY.values() if spec.default_config
    }
    return sorted(templates | defaults)


@pytest.mark.parametrize("filename", bundled_configurations())
def test_bundled_configuration_reads_true_downstream(filename: str) -> None:
    """A bundled tool configuration cites nothing a downstream repository lacks."""
    assert_shipped_text_reads_true_downstream(filename, get_data_content(filename))


def test_no_data_file_claimed_by_multiple_components() -> None:
    """Each data filename must belong to at most one component."""
    seen: dict[str, str] = {}
    duplicates: list[str] = []

    for comp in COMPONENTS:
        sources: list[str] = [e.source for e in comp.files]
        if isinstance(comp, ToolConfigComponent):
            sources.append(comp.source_file)
        for source_filename in sources:
            if source_filename in seen:
                duplicates.append(
                    f"{source_filename!r} claimed by both"
                    f" {seen[source_filename]!r} and {comp.name!r}"
                )
            seen[source_filename] = comp.name

    assert not duplicates, f"Duplicate file mappings: {duplicates}"


def test_file_ids_cover_all_multi_file_components() -> None:
    """Components with multiple files must report valid file identifiers."""
    for component in ("workflows", "labels", "skills"):
        assert COMPONENTS_BY_NAME[component].file_ids, f"{component} has none"


def test_workflow_file_ids_match_all_workflow_files() -> None:
    """The file identifiers of `workflows` match ALL_WORKFLOW_FILES."""
    assert COMPONENTS_BY_NAME["workflows"].file_ids == frozenset(ALL_WORKFLOW_FILES)


def test_component_file_ids_match_registry() -> None:
    """`Component.file_ids` returns the identifiers of its file entries."""
    for comp in COMPONENTS:
        expected = frozenset(entry.file_id for entry in comp.files)
        assert comp.file_ids == expected


def test_component_target_of_maps_every_file_id():
    """`Component.target_of` answers the declared target of each file entry."""
    for comp in COMPONENTS:
        for entry in comp.files:
            assert comp.target_of(entry.file_id) == entry.target
            assert comp.entry(entry.file_id) is entry
        assert comp.target_of("papaya.yaml") is None


def test_tool_components_have_no_file_ids() -> None:
    """Tool components (ruff, pytest, etc.) do not support file-level exclusion."""
    for c in COMPONENTS:
        if not isinstance(c, ToolConfigComponent):
            continue
        name = c.name
        assert COMPONENTS_BY_NAME[name].file_ids == frozenset()


def test_workflow_files_target_workflow_dir() -> None:
    """All workflow file entries must target .github/workflows/."""
    for entry in COMPONENTS_BY_NAME["workflows"].files:
        assert entry.target.startswith(".github/workflows/"), (
            f"Workflow entry {entry.file_id!r} targets {entry.target!r},"
            " expected .github/workflows/ prefix"
        )


def test_workflow_sources_are_yaml() -> None:
    """All workflow source files must be .yaml."""
    for entry in COMPONENTS_BY_NAME["workflows"].files:
        assert entry.source.endswith(".yaml"), (
            f"Workflow entry {entry.file_id!r} source {entry.source!r}"
            " is not a .yaml file"
        )


def test_skill_files_target_skill_dir() -> None:
    """All skill entries must target the .claude/skills/{id} folder itself."""
    for entry in COMPONENTS_BY_NAME["skills"].files:
        assert entry.tree, f"Skill entry {entry.file_id!r} is not a folder entry"
        assert entry.target == _skill_dir(entry.file_id), (
            f"Skill entry {entry.file_id!r} targets {entry.target!r},"
            f" expected {_skill_dir(entry.file_id)!r}"
        )


def test_skill_sources_follow_naming_convention() -> None:
    """Skill sources must be the bundled skills/{id} folder."""
    for entry in COMPONENTS_BY_NAME["skills"].files:
        expected_source = f"skills/{entry.file_id}"
        assert entry.source == expected_source, (
            f"Skill {entry.file_id!r}: source is {entry.source!r},"
            f" expected {expected_source!r}"
        )


def test_skill_file_id_matches_target_dir() -> None:
    """Skill file_id must match the directory name in the target path."""
    for entry in COMPONENTS_BY_NAME["skills"].files:
        parts = entry.target.split("/")
        # .claude/skills/{id}/SKILL.md → parts[2] is the id.
        assert parts[2] == entry.file_id, (
            f"Skill {entry.file_id!r}: target dir is {parts[2]!r}"
        )


def test_no_target_prefix_mixing_within_component() -> None:
    """Files within a component must not mix unrelated target directories."""
    for comp in COMPONENTS:
        if not comp.files:
            continue
        prefixes = {entry.target.split("/")[0] for entry in comp.files}
        # Allow mixing root files (no slash) with dotdir files within
        # a component (e.g., labels has both .github/ and root files).
        root_file = next(
            (entry.target for entry in comp.files if "/" not in entry.target),
            None,
        )
        if root_file is not None:
            prefixes.discard(root_file)
        assert len(prefixes) <= 1, (
            f"Component {comp.name!r} mixes target prefixes: {sorted(prefixes)}"
        )


def test_tool_config_rejects_missing_source_file() -> None:
    """ToolConfigComponent raises ValueError without source_file."""
    with pytest.raises(ValueError, match="requires source_file"):
        ToolConfigComponent(
            name="bad",
            description="test",
            tool_section="tool.bad",
        )


def test_tool_config_rejects_missing_tool_section() -> None:
    """ToolConfigComponent raises ValueError without tool_section."""
    with pytest.raises(ValueError, match="requires tool_section"):
        ToolConfigComponent(
            name="bad",
            description="test",
            source_file="bad.toml",
        )


def test_tool_config_rejects_files() -> None:
    """ToolConfigComponent raises ValueError with file entries."""
    with pytest.raises(ValueError, match="must not have files"):
        ToolConfigComponent(
            name="bad",
            description="test",
            source_file="bad.toml",
            tool_section="tool.bad",
            files=(FileEntry("bad.toml"),),
        )


def test_file_ids_unique_within_component() -> None:
    """File IDs must be unique within each component."""
    for comp in COMPONENTS:
        ids = [entry.file_id for entry in comp.files]
        assert len(ids) == len(set(ids)), (
            f"Component {comp.name!r} has duplicate file_ids:"
            f" {sorted(fid for fid in ids if ids.count(fid) > 1)}"
        )


def test_component_names_unique() -> None:
    """Component names must be unique across the registry."""
    names = [c.name for c in COMPONENTS]
    assert len(names) == len(set(names)), (
        f"Duplicate component names: {sorted(n for n in names if names.count(n) > 1)}"
    )


def test_every_config_key_gate_actually_reaches_its_field() -> None:
    """Every declared `config_key` must move its entry when the user flips it.

    A resolver that flattens every dotted key to one attribute name cannot
    reach a key living on a nested schema, like `metrics.sync`, so the entry
    reads as switched off. `Config.is_enabled` raises on a key with no field,
    and this test flips each gate the way a user would write it.

    Written against the whole registry rather than against that one entry: the
    fault is a property of how a gate is spelled, so any future entry naming a
    nested key would repeat it.
    """
    gates = [
        (f"{comp.name}", comp.config_key) for comp in COMPONENTS if comp.config_key
    ] + [
        (f"{comp.name}/{entry.file_id}", entry.config_key)
        for comp in COMPONENTS
        for entry in comp.files
        if entry.config_key
    ]
    assert gates, "no config-gated entry left to check"

    for label, key in gates:
        # Build the `[tool.repomatic]` table the user would write, nesting the
        # dotted key exactly as TOML would, and set it to the opposite of the
        # field's default.
        flipped = not Config().is_enabled(key)
        table: dict = {}
        node = table
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = flipped
        config = load_repomatic_config({"tool": {"repomatic": table}})

        entries = [e for c in COMPONENTS for e in c.files if e.config_key == key]
        subject = entries[0] if entries else COMPONENTS_BY_NAME[label]
        assert subject.is_enabled(config) is flipped, (
            f"{label} declares config_key {key!r}, but setting it to {flipped} "
            "left the gate unmoved: the key does not reach a Config field."
        )


def test_tools_with_bundled_defaults_not_init_components() -> None:
    """Tools with a bundled default_config must not also be init components.

    The tool runner already falls back to the bundled config at runtime when no
    native config exists (Level 3 in resolve_config). Copying the same file
    into downstream repos via init would be redundant pollution.
    """
    tools_with_defaults = {
        name for name, spec in TOOL_REGISTRY.items() if spec.default_config
    }
    file_components = {
        c.name for c in COMPONENTS if not isinstance(c, ToolConfigComponent)
    }
    overlap = tools_with_defaults & file_components
    assert not overlap, (
        f"Tools with default_config should not be file components:"
        f" {sorted(overlap)}."
        " The tool runner already uses the bundled config as a fallback."
    )


def test_init_reports_unmodified_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Init reports native config files that match bundled defaults."""
    write_project(tmp_path, monkeypatch)

    content = get_data_content("yamllint.yaml")
    (tmp_path / ".yamllint.yaml").write_text(content, encoding="UTF-8")

    result = run_init_here(tmp_path)
    assert ".yamllint.yaml" in result.unmodified_configs


def test_init_no_unmodified_when_different(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Init does not flag modified config files as unmodified."""
    write_project(tmp_path, monkeypatch)

    (tmp_path / ".yamllint.yaml").write_text(
        "rules:\n  line-length:\n    max: 80\n", encoding="UTF-8"
    )

    result = run_init_here(tmp_path)
    assert result.unmodified_configs == []


SUPERSEDED_DEPENDABOT = (
    "version: 2\n"
    "updates:\n"
    "  - package-ecosystem: github-actions\n"
    "    directory: /\n"
    "  - package-ecosystem: uv\n"
    "    directory: /\n"
)
"""A Dependabot config whose every update a repomatic job runs."""


def _write_dependabot(tmp_path: Path, text: str, name: str = "dependabot.yml") -> Path:
    """Write *text* as `.github/<name>` under *tmp_path*."""
    target = tmp_path / ".github" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="UTF-8")
    return target


def test_init_reports_a_superseded_dependabot_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Only `--delete-unmodified` deletes the file the report lists."""
    write_project(tmp_path, monkeypatch)
    _write_dependabot(tmp_path, SUPERSEDED_DEPENDABOT)

    result = run_init_here(tmp_path, components=("changelog",))

    assert result.superseded_configs == [".github/dependabot.yml"]
    assert result.deleted(DeletionPolicy()) == []
    assert result.deleted(DeletionPolicy(delete_unmodified=True)) == [
        ".github/dependabot.yml"
    ]


@pytest.mark.parametrize(
    ("text", "repomatic_table"),
    (
        pytest.param(
            SUPERSEDED_DEPENDABOT + "  - package-ecosystem: cargo\n    directory: /\n",
            "",
            id="uncovered-ecosystem",
        ),
        pytest.param("updates: [\n", "", id="unparseable"),
        pytest.param("version: 2\n", "", id="no-update"),
        pytest.param(
            SUPERSEDED_DEPENDABOT,
            'lint-repo.declined.dependabot.updates.uv = "Orchard closed."\n',
            id="declined",
        ),
        pytest.param(
            SUPERSEDED_DEPENDABOT,
            'lint-repo.declined.dependabot.updates.uv = ""\n',
            id="declined-with-no-reason",
        ),
        pytest.param(
            SUPERSEDED_DEPENDABOT,
            'lint-repo.declined.dependabot.updates.cargo = "Orchard closed."\n',
            id="record-declining-nothing",
        ),
        pytest.param(SUPERSEDED_DEPENDABOT, "uv-lock.sync = false\n", id="job-off"),
    ),
)
def test_init_keeps_a_dependabot_config_repomatic_does_not_supersede(
    text: str, repomatic_table: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A file asking for an update no job runs stays, as does any declined one.

    So does a file that does not parse, since nothing tells which updates it
    asks for. The `lint-repo` check names what to remove by hand.
    """
    write_project(tmp_path, monkeypatch, repomatic_table)
    target = _write_dependabot(tmp_path, text)

    result = run_init_here(tmp_path, components=("changelog",))
    result.prune(tmp_path, DeletionPolicy(delete_unmodified=True))

    assert result.superseded_configs == []
    assert target.exists()


@pytest.mark.parametrize("name", ["dependabot.yml", "dependabot.yaml"])
def test_init_cli_deletes_a_superseded_dependabot_config(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """`--delete-unmodified` deletes the file, and reports it as deleted.

    The `.github/` folder holds files repomatic does not own, so it stays.
    """
    write_project(tmp_path, monkeypatch)
    target = _write_dependabot(tmp_path, SUPERSEDED_DEPENDABOT, name)

    cli_result = CliRunner().invoke(
        repomatic,
        ["init", "changelog", "--delete-unmodified", "--output-dir", str(tmp_path)],
    )

    assert cli_result.exit_code == 0, cli_result.output
    assert not target.exists()
    assert target.parent.is_dir()
    assert (
        "Deleted 1 config file(s) whose updates repomatic jobs run:\n"
        f"  .github/{name}\n" in cli_result.output
    )


def test_init_cli_reports_a_superseded_dependabot_config_it_keeps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Without the flag, the report names the file and the flag that deletes it."""
    write_project(tmp_path, monkeypatch)
    target = _write_dependabot(tmp_path, SUPERSEDED_DEPENDABOT)

    cli_result = CliRunner().invoke(
        repomatic, ["init", "changelog", "--output-dir", str(tmp_path)]
    )

    assert cli_result.exit_code == 0, cli_result.output
    assert target.exists()
    assert (
        "Superseded: 1 config file(s) whose updates repomatic jobs run"
        " (use --delete-unmodified to remove):\n"
        "  .github/dependabot.yml\n" in cli_result.output
    )


def test_upgrade_record_lists_a_deleted_dependabot_config(git_tree: Path):
    """The upgrade record names the deleted file, like every other deletion."""
    result = InitResult(
        previous_pin="7.4.1",
        adopted_pin="7.4.2",
        superseded_configs=[".github/dependabot.yml"],
    )

    target = result.write_record(git_tree, DeletionPolicy(delete_unmodified=True))

    assert target is not None
    record = json.loads(target.read_text(encoding="UTF-8"))
    assert record["superseded_configs"] == [".github/dependabot.yml"]
    assert record["deleted"] == [".github/dependabot.yml"]


@pytest.mark.parametrize(
    "entry",
    [
        "workflows/debug.yaml",
        "workflows/tests.yaml",
        "workflows/autofix.yaml",
        "skills/upstream-audit",
        "labels/labels.toml",
    ],
)
def test_parse_component_entries_accepts_valid_qualified_entries(entry: str) -> None:
    """Qualified component/file entries are accepted by parse_component_entries."""
    components, files = parse_component_entries([entry])
    assert not components
    component = entry.split("/", maxsplit=1)[0]
    file_id = entry.split("/")[1]
    assert file_id in files[component]


@pytest.mark.parametrize("component", sorted(COMPONENTS_BY_NAME.keys()))
def test_parse_component_entries_accepts_all_bare_components(component: str) -> None:
    """Every component name is accepted as a bare exclude entry."""
    components, files = parse_component_entries([component])
    assert component in components
    assert not files


def test_parse_component_entries_bare_filename_without_component_fails() -> None:
    """Bare filenames like 'debug.yaml' must fail — qualified form required."""
    with pytest.raises(ValueError, match="Unknown entry"):
        parse_component_entries(["debug.yaml"])


def test_parse_component_entries_bare_skill_name_without_component_fails() -> None:
    """Bare skill identifiers like 'repomatic-ship' must fail."""
    with pytest.raises(ValueError, match="Unknown entry"):
        parse_component_entries(["repomatic-ship"])


@pytest.mark.parametrize(
    ("entry", "match"),
    [
        ("nonexistent", "Unknown entry"),
        ("workflows/nonexistent.yaml", "Unknown file"),
        ("labels/nonexistent.toml", "Unknown file"),
        ("skills/nonexistent-skill", "Unknown file"),
        ("ruff/something", "does not support file-level"),
        ("pytest/something", "does not support file-level"),
    ],
)
def test_parse_component_entries_rejects_invalid_entries(
    entry: str, match: str
) -> None:
    """Invalid entries produce hard ValueError failures."""
    with pytest.raises(ValueError, match=match):
        parse_component_entries([entry])


# --- Qualified CLI selection tests ---


def test_init_single_skill(tmp_path: Path):
    """Qualified entry creates only the specified skill."""
    result = run_init_here(tmp_path, components=("skills/repomatic-topics",))
    assert result.created == [".claude/skills/repomatic-topics/SKILL.md"]


def test_init_multiple_qualified_same_component(tmp_path: Path):
    """Multiple qualified entries for same component creates all specified."""
    result = run_init_here(
        tmp_path, components=("skills/repomatic-topics", "skills/repomatic-init")
    )
    created_set = set(result.created)
    assert created_set == {
        ".claude/skills/repomatic-topics/SKILL.md",
        ".claude/skills/repomatic-init/SKILL.md",
    }


def test_init_bare_overrides_qualified(tmp_path: Path):
    """Bare component name includes all files, ignoring qualified filter."""
    result = run_init_here(tmp_path, components=("skills", "skills/repomatic-topics"))
    # All skills created: explicit component request bypasses scope.
    total_skills = sum(
        written_file_count(f) for f in COMPONENTS_BY_NAME["skills"].files
    )
    assert len(result.created) == total_skills


def test_init_mixed_bare_and_qualified(tmp_path: Path):
    """Bare + qualified for different components work independently."""
    result = run_init_here(tmp_path, components=("labels", "skills/repomatic-topics"))
    created_set = set(result.created)
    assert created_set == {
        "labels.toml",
        ".claude/skills/repomatic-topics/SKILL.md",
    }


def test_init_qualified_workflow(tmp_path: Path):
    """Single workflow file selection."""
    result = run_init_here(tmp_path, components=("workflows/autofix.yaml",))
    assert len(result.created) == 1
    assert result.created[0] == ".github/workflows/autofix.yaml"


def test_init_qualified_scope_bypassed_when_explicit(tmp_path: Path):
    """Explicit selection bypasses scope: awesome-triage created in non-awesome repo."""
    result = run_init_here(
        tmp_path, components=("skills/awesome-triage",), repo_slug="user/some-project"
    )
    assert result.created == [".claude/skills/awesome-triage/SKILL.md"]


def test_init_qualified_selection_context_in_error():
    """Qualified selection uses 'selection' context in error messages."""
    with pytest.raises(ValueError, match="Unknown selection"):
        run_init(
            output_dir=Path("/tmp"),
            components=("nonexistent",),
            config=load_repomatic_config(),
        )


def test_init_awesome_template_not_auto_included_with_explicit_components(
    tmp_path: Path,
):
    """awesome-template is not auto-included when explicit components are given."""
    result = run_init_here(
        tmp_path, components=("skills/repomatic-topics",), repo_slug="user/awesome-list"
    )
    created_set = set(result.created)
    assert created_set == {".claude/skills/repomatic-topics/SKILL.md"}


def test_awesome_template_rerun_writes_nothing(tmp_path: Path):
    """The URLs are rewritten before the comparison, so a re-run is a no-op."""
    first = run_init(
        output_dir=tmp_path,
        components=("awesome-template",),
        repo_slug="fruit/awesome-papaya",
        config=Config(),
    )
    assert ".github/contributing.md" in first.created

    second = run_init(
        output_dir=tmp_path,
        components=("awesome-template",),
        repo_slug="fruit/awesome-papaya",
        config=Config(),
    )

    assert second.created == []
    assert second.updated == []


def test_awesome_template_sync_disabled_writes_nothing(tmp_path: Path):
    """`awesome-template.sync = false` skips the template, even when named."""
    result = run_init(
        output_dir=tmp_path,
        components=("awesome-template",),
        repo_slug="fruit/awesome-papaya",
        config=Config(awesome_template_sync=False),
    )

    assert result.created == []
    assert not (tmp_path / ".github").exists()


def test_awesome_template_rewrites_every_link_to_the_template(tmp_path: Path):
    """A link to the template repository names the repository instead.

    A path (`/blob/main/...`) and a fragment (`#readme`) both follow the slug.
    """
    run_init(
        output_dir=tmp_path,
        components=("awesome-template",),
        repo_slug="fruit/awesome-papaya",
        config=Config(),
    )

    contributing = (tmp_path / ".github" / "contributing.md").read_text(
        encoding="UTF-8"
    )
    assert "kdeldycke/awesome-template" not in contributing
    assert "https://github.com/fruit/awesome-papaya#readme" in contributing
    new_link = (tmp_path / ".github" / "ISSUE_TEMPLATE" / "new-link.yaml").read_text(
        encoding="UTF-8"
    )
    assert "https://github.com/fruit/awesome-papaya/blob/main/" in new_link


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "/kdeldycke/awesome-template/issues",
            "/fruit/awesome-papaya/issues",
            id="path",
        ),
        pytest.param(
            "/kdeldycke/awesome-template#readme",
            "/fruit/awesome-papaya#readme",
            id="fragment",
        ),
        pytest.param(
            "/kdeldycke/awesome-template)",
            "/fruit/awesome-papaya)",
            id="end-of-link",
        ),
        pytest.param(
            "/kdeldycke/awesome-template-v2/issues",
            "/kdeldycke/awesome-template-v2/issues",
            id="longer-name",
        ),
    ],
)
def test_awesome_template_url_pattern(text: str, expected: str):
    """Only a link to the template repository itself is rewritten."""
    assert AWESOME_TEMPLATE_URL_RE.sub("/fruit/awesome-papaya", text) == expected


# --- tomlrt contract tests ---
#
# These tests guard the assumptions `_update_tool_config` makes about its
# underlying TOML library. It returns the text `tomlrt.dumps` writes with no
# post-processing, so a library regression must fail here before it can corrupt
# a downstream pyproject.toml.

_TOOL_CONFIG_COMPONENTS = [c for c in COMPONENTS if isinstance(c, ToolConfigComponent)]


@pytest.mark.parametrize("comp", _TOOL_CONFIG_COMPONENTS, ids=lambda c: c.name)
def test_update_tool_config_output_contract(comp: ToolConfigComponent) -> None:
    r"""Syncing any tool-config component yields well-formed, well-spaced TOML.

    Three invariants the production path has no other guard for, checked on one
    sync per component:

    - Non-empty output. tomlrt 1.7.3, 1.7.4, and the main-branch SHA briefly
      pinned in `pyproject.toml` each shipped fixes for a shape where
      `tomlrt.dumps` returned an empty string with no exception.
    - Section spacing. Nothing rewrites the string `tomlrt.dumps` returns, so a
      library regression reintroducing ``]\n[`` collisions or triple-blank gaps
      must fail here.
    - A terminal newline. When the template's prefix-strip drops the source's
      trailing newline, the last KV slot loses its EOL trivia and every
      regenerated PR diff grows a ``\ No newline at end of file``.
    """
    tool_name = comp.tool_section.removeprefix("tool.")
    seed = (
        '[project]\nname = "fixture"\n\n'
        f"[{comp.tool_section}]\n"
        'local_only_key = "preserved"\n'
    )

    result = _sync_tool_config(seed, comp)

    assert result is not None, "expected the sync to modify the seed"
    assert result.strip(), "tomlrt produced an empty document"
    parsed = tomlrt.loads(result)
    assert tool_name in parsed["tool"]
    assert parsed["tool"][tool_name].get("local_only_key") == "preserved"

    no_blank = re.search(r"[^\n]\n\[(?!\[)", result)
    assert no_blank is None, (
        f"section header without preceding blank line at offset "
        f"{no_blank.start()} in {comp.name} output"
    )
    assert "\n\n\n" not in result, f"triple blank line in {comp.name} output"
    assert result.endswith("\n"), (
        f"{comp.name}: synced output missing terminal newline; "
        f"last 60 chars: {result[-60:]!r}"
    )


def test_tomlrt_aot_only_section_overwrite_invariant() -> None:
    """A populate-then-overwrite of an AoT-only section preserves the document.

    Mirrors the ``_graft_local_additions`` + cross-doc assign path from
    ``_update_tool_config``: parse a pyproject with a ``[project]``
    preamble followed by an AoT-only target section, build a fresh
    detached section with ``Table.section()`` from an AoT-only template,
    populate it with the existing AoT entries, then assign the new
    section back into the document.

    Earlier tomlrt releases silently dropped the entire document body in
    this configuration: ``tomlrt.dumps(doc)`` returned an empty string
    with no exception. The 1.7.5 changelog entry "Overwriting a key with
    a body-less section (one whose only child is an array-of-tables) no
    longer wipes the whole document on dump" fixed it; this test pins
    the contract so a future tomlrt bump that regresses it fails CI
    instead of silently corrupting downstream ``pyproject.toml`` files.
    No bundled ``ToolConfigComponent`` ships an AoT-only template today,
    so a regression would not otherwise surface through the ``sync-*``
    autofix jobs until a user defined one.
    """
    src = '[project]\nname = "demo"\n\n[[tool.example.items]]\nkey = "existing"\n'
    doc = tomlrt.loads(src)
    new_section = tomlrt.Table.section(tomlrt.loads('[[items]]\nkey = "template"\n'))
    for entry in doc["tool"]["example"]["items"]:
        new_section["items"].append(entry)
    doc["tool"]["example"] = new_section

    result = tomlrt.dumps(doc)
    assert result.strip(), "tomlrt produced an empty dump"
