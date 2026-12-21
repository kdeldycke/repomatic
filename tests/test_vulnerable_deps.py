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

"""Tests for vulnerability advisory collection (`uv audit` + GitHub Advisory DB)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from repomatic.config import VulnerableDepsConfig
from repomatic.deps.audit import (
    AUDIT_HEADER_DEFS,
    AdvisorySource,
    VulnerablePackage,
    _run_uv_audit,
    collect_vulnerable_packages,
    fetch_dependabot_alerts,
    fix_vulnerable_deps,
    format_vulnerability_table,
    parse_uv_audit_json,
)
from repomatic.github.gh import GhCommandError, GhOutputError

ALERTS_FIXTURE = [
    {
        "number": 6,
        "state": "open",
        "dependency": {
            "package": {"ecosystem": "pip", "name": "raspberry"},
            "manifest_path": "uv.lock",
            "scope": "runtime",
        },
        "security_advisory": {
            "ghsa_id": "GHSA-fruit-1111-aaaa",
            "summary": "Raspberry juice leak under concurrent picking",
            "html_url": "https://github.com/advisories/GHSA-fruit-1111-aaaa",
        },
        "security_vulnerability": {
            "package": {"ecosystem": "pip", "name": "raspberry"},
            "first_patched_version": {"identifier": "3.1.47"},
            "vulnerable_version_range": "< 3.1.47",
            "severity": "high",
        },
    },
    {
        "number": 7,
        "state": "open",
        "dependency": {
            "package": {"ecosystem": "pip", "name": "raspberry"},
            "manifest_path": "uv.lock",
            "scope": "runtime",
        },
        "security_advisory": {
            "ghsa_id": "GHSA-fruit-2222-bbbb",
            "summary": "Raspberry seed validation bypass",
            "html_url": "https://github.com/advisories/GHSA-fruit-2222-bbbb",
        },
        "security_vulnerability": {
            "package": {"ecosystem": "pip", "name": "raspberry"},
            "first_patched_version": {"identifier": "3.1.47"},
            "vulnerable_version_range": ">= 3.1.30, < 3.1.47",
            "severity": "high",
        },
    },
]


def test_config_default_sources_mirror_advisory_source_enum():
    """`VulnerableDepsConfig.sources` default must list every `AdvisorySource`.

    The default is spelled out as a literal in {mod}`repomatic.config` rather
    than derived from {class}`~repomatic.deps.audit.AdvisorySource`,
    because the module boundary forbids the derivation: `config` is a low-level
    module that `repomatic.deps.audit` imports, so `config` cannot import the enum
    back without a circular dependency. This test is the enforcement that keeps
    the literal in step with the enum's members and their declaration order.
    """
    assert VulnerableDepsConfig().sources == [source.value for source in AdvisorySource]


def test_fetch_dependabot_alerts_parses_each_entry():
    """Each alert maps to one VulnerablePackage tagged with GHSA source."""
    with patch(
        "repomatic.deps.audit.gh_json",
        return_value=ALERTS_FIXTURE,
    ):
        result = fetch_dependabot_alerts("orchard/raspberry")

    assert len(result) == 2
    for v in result:
        assert v.name == "raspberry"
        assert v.fixed_version == "3.1.47"
        assert v.sources == {AdvisorySource.GITHUB_ADVISORIES}
        assert v.advisory_url.startswith("https://github.com/advisories/GHSA-")


def test_fetch_dependabot_alerts_skips_entries_without_fix():
    """Alerts lacking first_patched_version are filtered out."""
    no_fix = [
        {
            "security_advisory": {"ghsa_id": "GHSA-cookbook-7777-zzzz", "summary": "x"},
            "security_vulnerability": {
                "package": {"name": "muffin", "ecosystem": "pip"},
                "first_patched_version": None,
            },
            "dependency": {"manifest_path": "uv.lock"},
        },
    ]
    with patch(
        "repomatic.deps.audit.gh_json",
        return_value=no_fix,
    ):
        assert fetch_dependabot_alerts("orchard/raspberry") == []


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(GhCommandError("HTTP 403"), id="api-error"),
        pytest.param(GhOutputError("not json"), id="invalid-json"),
    ],
)
def test_fetch_dependabot_alerts_degrades_to_empty(error):
    """Network/auth failures and unparsable responses degrade to an empty list."""
    with patch("repomatic.deps.audit.gh_json", side_effect=error):
        assert fetch_dependabot_alerts("orchard/raspberry") == []


@pytest.fixture
def lock_with_raspberry(tmp_path):
    """Create a uv.lock containing a single 'raspberry' package."""
    lock = tmp_path / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "raspberry"\nversion = "3.1.46"\n',
        encoding="UTF-8",
    )
    return lock


def test_collect_unions_uv_audit_and_ghsa(lock_with_raspberry):
    """Same package, different advisories: both kept, sources distinct."""
    audit_only = VulnerablePackage(
        name="raspberry",
        current_version="3.1.46",
        advisory_id="PYSEC-3333-cccc",
        advisory_title="Raspberry stem rot",
        fixed_version="3.1.47",
        advisory_url="https://example.com/PYSEC-3333-cccc",
        sources={AdvisorySource.UV_AUDIT},
    )
    with (
        patch("repomatic.deps.audit._run_uv_audit", return_value=[audit_only]),
        patch(
            "repomatic.deps.audit.gh_json",
            return_value=ALERTS_FIXTURE,
        ),
    ):
        merged = collect_vulnerable_packages(
            lock_with_raspberry, repo="orchard/raspberry"
        )

    advisory_ids = sorted(v.advisory_id for v in merged)
    assert advisory_ids == [
        "GHSA-fruit-1111-aaaa",
        "GHSA-fruit-2222-bbbb",
        "PYSEC-3333-cccc",
    ]
    # GHSA-only entries must have current_version backfilled from the lock.
    for v in merged:
        assert v.current_version == "3.1.46"


def test_collect_dedupes_when_advisory_id_matches(lock_with_raspberry):
    """Same package + same advisory ID across sources: merged into one entry."""
    same_advisory_audit = VulnerablePackage(
        name="raspberry",
        current_version="3.1.46",
        advisory_id="GHSA-fruit-1111-aaaa",
        advisory_title="",  # missing in audit, filled from GHSA
        fixed_version="3.1.47",
        advisory_url="",
        sources={AdvisorySource.UV_AUDIT},
    )
    with (
        patch(
            "repomatic.deps.audit._run_uv_audit",
            return_value=[same_advisory_audit],
        ),
        patch(
            "repomatic.deps.audit.gh_json",
            return_value=ALERTS_FIXTURE[:1],
        ),
    ):
        merged = collect_vulnerable_packages(
            lock_with_raspberry, repo="orchard/raspberry"
        )

    assert len(merged) == 1
    only = merged[0]
    assert only.sources == {
        AdvisorySource.UV_AUDIT,
        AdvisorySource.GITHUB_ADVISORIES,
    }
    # Missing audit fields backfilled from the GHSA entry.
    assert only.advisory_title == "Raspberry juice leak under concurrent picking"
    assert only.advisory_url.endswith("GHSA-fruit-1111-aaaa")


def test_collect_skips_ghsa_when_repo_missing(lock_with_raspberry):
    """No repo argument means the GHSA source is skipped entirely."""
    with (
        patch("repomatic.deps.audit._run_uv_audit", return_value=[]),
        patch("repomatic.deps.audit.gh_json") as gh,
    ):
        result = collect_vulnerable_packages(lock_with_raspberry, repo=None)

    assert result == []
    gh.assert_not_called()


def test_collect_respects_sources_filter(lock_with_raspberry):
    """Only the explicitly requested sources are queried."""
    with (
        patch("repomatic.deps.audit._run_uv_audit") as audit,
        patch(
            "repomatic.deps.audit.gh_json",
            return_value=ALERTS_FIXTURE,
        ),
    ):
        result = collect_vulnerable_packages(
            lock_with_raspberry,
            repo="orchard/raspberry",
            sources=[AdvisorySource.GITHUB_ADVISORIES],
        )

    audit.assert_not_called()
    assert all(v.sources == {AdvisorySource.GITHUB_ADVISORIES} for v in result)


def test_collect_backfills_current_version_across_case_difference(tmp_path):
    """GHSA reports `GitPython`, lock stores `gitpython` — backfill must match."""
    lock = tmp_path / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "gitpython"\nversion = "3.1.46"\n',
        encoding="UTF-8",
    )
    alert = [
        {
            "security_advisory": {"ghsa_id": "GHSA-orchard-aaaa-bbbb", "summary": "x"},
            "security_vulnerability": {
                "package": {"name": "GitPython", "ecosystem": "pip"},
                "first_patched_version": {"identifier": "3.1.47"},
            },
            "dependency": {"manifest_path": "uv.lock"},
        },
    ]
    with (
        patch("repomatic.deps.audit._run_uv_audit", return_value=[]),
        patch(
            "repomatic.deps.audit.gh_json",
            return_value=alert,
        ),
    ):
        result = collect_vulnerable_packages(lock, repo="orchard/gitpython")

    assert len(result) == 1
    assert result[0].current_version == "3.1.46"


def test_collect_matches_an_alert_to_each_locked_version_its_range_covers(tmp_path):
    """An alert on a forked package names the version its range covers.

    The lock lists the covered version first, so reading the last one would
    report the release that holds the fix.
    """
    lock = tmp_path / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "raspberry"\nversion = "3.1.46"\n\n'
        '[[package]]\nname = "raspberry"\nversion = "4.0.0"\n',
        encoding="UTF-8",
    )
    with (
        patch("repomatic.deps.audit._run_uv_audit", return_value=[]),
        patch("repomatic.deps.audit.gh_json", return_value=ALERTS_FIXTURE[:1]),
    ):
        result = collect_vulnerable_packages(lock, repo="orchard/raspberry")

    assert [v.current_version for v in result] == ["3.1.46"]


def test_collect_skips_an_alert_no_locked_version_matches(tmp_path):
    """An alert stays open until Dependabot scans a lock that already holds the fix."""
    lock = tmp_path / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "raspberry"\nversion = "3.1.47"\n', encoding="UTF-8"
    )
    with (
        patch("repomatic.deps.audit._run_uv_audit", return_value=[]),
        patch("repomatic.deps.audit.gh_json", return_value=ALERTS_FIXTURE),
    ):
        assert collect_vulnerable_packages(lock, repo="orchard/raspberry") == []


def test_collect_matches_the_alerts_it_is_given(lock_with_raspberry):
    """Alerts already fetched are matched against the lock without a new fetch."""
    with patch("repomatic.deps.audit.gh_json", return_value=ALERTS_FIXTURE):
        alerts = fetch_dependabot_alerts("orchard/raspberry")
    with (
        patch("repomatic.deps.audit._run_uv_audit", return_value=[]),
        patch("repomatic.deps.audit.gh_json") as gh,
    ):
        result = collect_vulnerable_packages(lock_with_raspberry, alerts=alerts)

    gh.assert_not_called()
    assert [v.advisory_id for v in result] == [
        "GHSA-fruit-1111-aaaa",
        "GHSA-fruit-2222-bbbb",
    ]
    # Each scan matches the alerts against its own lock: they keep no version.
    assert [alert.current_version for alert in alerts] == ["", ""]


def test_format_vulnerability_table_includes_sources_column():
    """The rendered table credits each advisory's source(s)."""
    vulns = [
        VulnerablePackage(
            name="apricot",
            current_version="1.0",
            advisory_id="GHSA-orchard-9999-yyyy",
            advisory_title="Apricot pit cracking",
            fixed_version="1.1",
            advisory_url="https://example.com/orchard",
            sources={AdvisorySource.UV_AUDIT, AdvisorySource.GITHUB_ADVISORIES},
        ),
    ]
    table = format_vulnerability_table(vulns)
    assert "Sources" in table
    assert "`uv-audit`" in table
    assert "`github-advisories`" in table


def test_format_vulnerability_table_links_each_source_to_its_url():
    """Each source name in the Sources column links to its own advisory page."""
    vulns = [
        VulnerablePackage(
            name="apricot",
            current_version="1.0",
            advisory_id="GHSA-orchard-9999-yyyy",
            advisory_title="Apricot pit cracking",
            fixed_version="1.1",
            advisory_url="https://github.com/advisories/GHSA-orchard-9999-yyyy",
            sources={AdvisorySource.UV_AUDIT, AdvisorySource.GITHUB_ADVISORIES},
            source_urls={
                AdvisorySource.UV_AUDIT: "https://osv.dev/vulnerability/PYSEC",
                AdvisorySource.GITHUB_ADVISORIES: (
                    "https://github.com/advisories/GHSA-orchard-9999-yyyy"
                ),
            },
        ),
    ]
    table = format_vulnerability_table(vulns)
    assert "[`uv-audit`](https://osv.dev/vulnerability/PYSEC)" in table
    assert (
        "[`github-advisories`](https://github.com/advisories/GHSA-orchard-9999-yyyy)"
    ) in table


def test_collect_keeps_distinct_per_source_urls(lock_with_raspberry):
    """Merging same advisory from two sources retains both URLs."""
    audit = VulnerablePackage(
        name="raspberry",
        current_version="3.1.46",
        advisory_id="GHSA-fruit-1111-aaaa",
        advisory_title="",
        fixed_version="3.1.47",
        advisory_url="https://osv.dev/vulnerability/PYSEC-raspberry",
        sources={AdvisorySource.UV_AUDIT},
        source_urls={
            AdvisorySource.UV_AUDIT: "https://osv.dev/vulnerability/PYSEC-raspberry",
        },
    )
    with (
        patch("repomatic.deps.audit._run_uv_audit", return_value=[audit]),
        patch(
            "repomatic.deps.audit.gh_json",
            return_value=ALERTS_FIXTURE[:1],
        ),
    ):
        merged = collect_vulnerable_packages(
            lock_with_raspberry, repo="orchard/raspberry"
        )

    assert len(merged) == 1
    only = merged[0]
    assert only.source_urls[AdvisorySource.UV_AUDIT].startswith("https://osv.dev/")
    assert only.source_urls[AdvisorySource.GITHUB_ADVISORIES].startswith(
        "https://github.com/advisories/"
    )


def test_parse_uv_audit_json_maps_fields():
    """A preview report maps onto VulnerablePackage, preferring display_id."""
    report = {
        "schema": {"version": "preview"},
        "summary": {
            "audited_packages": 10,
            "vulnerabilities": 1,
            "adverse_statuses": 0,
        },
        "vulnerabilities": [
            {
                "dependency": {"name": "raspberry", "version": "3.1.46"},
                "id": "PYSEC-2026-1",
                "display_id": "GHSA-fruit-1111-aaaa",
                "aliases": ["CVE-2026-0001", "PYSEC-2026-1"],
                "summary": "Raspberry juice leak under concurrent picking",
                "link": "https://osv.dev/vulnerability/PYSEC-2026-1",
                "fix_versions": ["3.1.47", "4.0.1"],
            },
        ],
        "adverse_statuses": [],
    }
    vulns = parse_uv_audit_json(json.dumps(report))

    assert vulns is not None
    assert len(vulns) == 1
    only = vulns[0]
    assert only.name == "raspberry"
    assert only.current_version == "3.1.46"
    # display_id wins over the OSV primary id for the human-facing identifier.
    assert only.advisory_id == "GHSA-fruit-1111-aaaa"
    assert only.advisory_title == "Raspberry juice leak under concurrent picking"
    # Every fix branch is preserved, not just the first.
    assert only.fixed_version == "3.1.47, 4.0.1"
    assert only.advisory_url.endswith("PYSEC-2026-1")
    # All other identifiers become aliases; the primary is excluded.
    assert only.aliases == {"CVE-2026-0001", "PYSEC-2026-1"}
    assert only.sources == {AdvisorySource.UV_AUDIT}


def test_parse_uv_audit_json_no_vulnerabilities():
    """A valid report with zero findings is an empty list, not a fallback."""
    report = {"schema": {"version": "preview"}, "vulnerabilities": []}
    assert parse_uv_audit_json(json.dumps(report)) == []


@pytest.mark.parametrize(
    "output",
    (
        pytest.param("", id="empty"),
        pytest.param("   \n  ", id="whitespace"),
        pytest.param("<<not json>>", id="malformed"),
        pytest.param("[1, 2, 3]", id="not-an-object"),
        pytest.param(json.dumps({"schema": {"version": "v2"}}), id="unknown-schema"),
        pytest.param(json.dumps({"vulnerabilities": []}), id="missing-schema"),
    ),
)
def test_parse_uv_audit_json_raises_on_unusable_output(output):
    """Unusable JSON raises so the scanner fails loud, never silently empty."""
    with pytest.raises(RuntimeError):
        parse_uv_audit_json(output)


def test_collect_dedupes_across_sources_via_alias(lock_with_raspberry):
    """A PYSEC from uv audit and its aliased GHSA from Dependabot merge."""
    audit = VulnerablePackage(
        name="raspberry",
        current_version="3.1.46",
        advisory_id="PYSEC-2026-1",
        advisory_title="Raspberry juice leak under concurrent picking",
        fixed_version="3.1.47",
        advisory_url="https://osv.dev/vulnerability/PYSEC-2026-1",
        aliases={"GHSA-fruit-1111-aaaa"},
        sources={AdvisorySource.UV_AUDIT},
    )
    with (
        patch("repomatic.deps.audit._run_uv_audit", return_value=[audit]),
        patch(
            "repomatic.deps.audit.gh_json",
            return_value=ALERTS_FIXTURE[:1],  # GHSA-fruit-1111-aaaa
        ),
    ):
        merged = collect_vulnerable_packages(
            lock_with_raspberry, repo="orchard/raspberry"
        )

    assert len(merged) == 1
    only = merged[0]
    assert only.sources == {
        AdvisorySource.UV_AUDIT,
        AdvisorySource.GITHUB_ADVISORIES,
    }
    # uv is collected first, so its PYSEC stays primary and GHSA is an alias.
    assert only.advisory_id == "PYSEC-2026-1"
    assert "GHSA-fruit-1111-aaaa" in only.aliases


def test_fix_restores_the_lock_when_the_upgrade_moves_nothing(tmp_path):
    """An unreachable fix must leave `uv.lock` byte-identical.

    uv writes the `--exclude-newer-package` overrides it is handed into the
    lock's `[options]` table even when the resolution does not move, so a
    vulnerability capped out of reach by another dependency would otherwise
    dirty the file with a lone metadata line. That is enough for the
    `fix-vulnerable-deps` job to open a pull request carrying no fix and an
    empty report.
    """
    lock = tmp_path / "uv.lock"
    original = (
        "[options]\n"
        'exclude-newer-span = "P1W"\n'
        "\n"
        "[options.exclude-newer-package]\n"
        'papaya = "2026-08-11T00:00:00Z"\n'
        "\n"
        "[[package]]\n"
        'name = "raspberry"\n'
        'version = "3.1.46"\n'
    )
    lock.write_text(original, encoding="UTF-8")
    (tmp_path / "pyproject.toml").write_text(
        '[tool.uv]\nexclude-newer = "1 week"\n', encoding="UTF-8"
    )

    vuln = VulnerablePackage(
        name="raspberry",
        current_version="3.1.46",
        advisory_id="GHSA-fruit-1111-aaaa",
        advisory_title="Raspberry juice leak under concurrent picking",
        fixed_version="3.1.47",
        advisory_url="https://github.com/advisories/GHSA-fruit-1111-aaaa",
        sources={AdvisorySource.UV_AUDIT},
    )

    def record_the_override(*args, **kwargs):
        """Stand in for `uv lock`: log the override, resolve the same version."""
        lock.write_text(
            original.replace(
                'papaya = "2026-08-11T00:00:00Z"\n',
                'papaya = "2026-08-11T00:00:00Z"\n'
                'raspberry = { timestamp = "0001-01-01T00:00:00Z", span = "PT0S" }\n',
            ),
            encoding="UTF-8",
        )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch(
            "repomatic.deps.audit.collect_vulnerable_packages",
            return_value=[vuln],
        ),
        patch(
            "repomatic.deps.uv.subprocess.run",
            side_effect=record_the_override,
        ),
    ):
        result = fix_vulnerable_deps(lock)

    assert not result.has_fixes
    assert result.vulnerabilities == [vuln]
    assert lock.read_text(encoding="UTF-8") == original


def test_fix_freezes_a_fix_still_inside_the_window(tmp_path):
    """A patched release younger than the window gets an exemption that holds it.

    Reads and writes `pyproject.toml` once, and the report links the move to
    its comparison URL once the release notes name a tag.
    """
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "[options]\n"
        'exclude-newer-span = "P1W"\n'
        "\n"
        "[[package]]\n"
        'name = "raspberry"\n'
        'version = "3.1.46"\n'
        'sdist = { upload-time = "2026-01-01T00:00:00Z" }\n',
        encoding="UTF-8",
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[tool.uv]\nexclude-newer = "1 week"\n', encoding="UTF-8")
    fresh = (datetime.now(UTC) - timedelta(days=1)).replace(microsecond=0)
    vuln = VulnerablePackage(
        name="raspberry",
        current_version="3.1.46",
        advisory_id="GHSA-fruit-1111-aaaa",
        advisory_title="Raspberry juice leak under concurrent picking",
        fixed_version="3.1.47",
        advisory_url="https://github.com/advisories/GHSA-fruit-1111-aaaa",
        sources={AdvisorySource.UV_AUDIT},
    )

    def upgrade(cmd, **kwargs):
        """Stand in for `uv lock`: only a lifted cooldown reaches the fix."""
        if "raspberry=0 day" in cmd:
            lock.write_text(
                lock
                .read_text(encoding="UTF-8")
                .replace('"3.1.46"', '"3.1.470"')
                .replace("2026-01-01T00:00:00Z", fresh.strftime("%Y-%m-%dT%H:%M:%SZ")),
                encoding="UTF-8",
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    notes = {
        "raspberry": ("https://github.com/orchard/raspberry", [("v3.1.470", "Fix")])
    }
    with (
        # The scan of the upgraded lock finds the advisory gone.
        patch(
            "repomatic.deps.audit.collect_vulnerable_packages",
            side_effect=[[vuln], []],
        ),
        patch("repomatic.deps.uv.subprocess.run", side_effect=upgrade) as run,
        patch("repomatic.deps.audit.fetch_release_notes", return_value=notes),
    ):
        result = fix_vulnerable_deps(lock)

    assert result.changes == [("raspberry", "3.1.46", "3.1.470")]
    cmd = run.call_args.args[0]
    assert cmd[cmd.index("--exclude-newer-package") + 1] == "raspberry=0 day"
    assert cmd[-2:] == ["--exclude-newer", "1 week"]
    expected = (fresh + timedelta(days=2)).strftime("%Y-%m-%dT00:00:00Z")
    assert f'raspberry = "{expected}"' in pyproject.read_text(encoding="UTF-8")
    report = result.render(fresh.date())
    assert "https://github.com/orchard/raspberry/compare/v3.1.46...v3.1.470" in report


def test_fix_keeps_the_cooldown_when_a_patched_release_clears_it(tmp_path):
    """A patched release older than the window needs no bypass.

    Lifting the cooldown would reach a release one day old, and freeze it in an
    exemption. The upgrade within the window fixes the advisory first.
    """
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "[options]\n"
        'exclude-newer-span = "P1W"\n'
        "\n"
        "[[package]]\n"
        'name = "raspberry"\n'
        'version = "3.1.46"\n'
        'sdist = { upload-time = "2026-01-01T00:00:00Z" }\n',
        encoding="UTF-8",
    )
    pyproject = tmp_path / "pyproject.toml"
    settings = '[tool.uv]\nexclude-newer = "1 week"\n'
    pyproject.write_text(settings, encoding="UTF-8")
    fresh = _fresh_upload_time()

    def upgrade(cmd, **kwargs):
        """Stand in for `uv lock`: the cooldown holds back the newest release."""
        if "raspberry=0 day" in cmd:
            version, uploaded = "3.1.48", fresh
        else:
            version, uploaded = "3.1.47", "2026-01-02T00:00:00Z"
        lock.write_text(
            lock
            .read_text(encoding="UTF-8")
            .replace('"3.1.46"', f'"{version}"')
            .replace("2026-01-01T00:00:00Z", uploaded),
            encoding="UTF-8",
        )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def audit(lock_path):
        """Stand in for `uv audit`: flag the vulnerable version if still locked."""
        if '"3.1.46"' not in lock_path.read_text(encoding="UTF-8"):
            return []
        return [
            VulnerablePackage(
                name="raspberry",
                current_version="3.1.46",
                advisory_id="GHSA-fruit-1111-aaaa",
                advisory_title="Raspberry juice leak under concurrent picking",
                fixed_version="3.1.47",
                advisory_url="https://github.com/advisories/GHSA-fruit-1111-aaaa",
                sources={AdvisorySource.UV_AUDIT},
            )
        ]

    with (
        patch("repomatic.deps.audit._run_uv_audit", side_effect=audit),
        patch("repomatic.deps.uv.subprocess.run", side_effect=upgrade) as run,
        patch("repomatic.deps.audit.fetch_release_notes", return_value={}),
    ):
        result = fix_vulnerable_deps(lock)

    assert result.changes == [("raspberry", "3.1.46", "3.1.47")]
    assert run.call_count == 1
    assert "--exclude-newer-package" not in run.call_args.args[0]
    assert pyproject.read_text(encoding="UTF-8") == settings


def test_fix_lifts_the_cooldown_for_an_advisory_the_cooled_fix_leaves(tmp_path):
    """A release inside the window still fixes what the older patched one left.

    `3.1.47` clears the window and fixes the first advisory. Only `3.1.48`, one
    day old, also fixes the second, so the lifted pass takes the package there.
    """
    template = (
        "[options]\n"
        'exclude-newer-span = "P1W"\n'
        "\n"
        "[[package]]\n"
        'name = "raspberry"\n'
        'version = "{version}"\n'
        'sdist = {{ upload-time = "{uploaded}" }}\n'
    )
    lock = tmp_path / "uv.lock"
    lock.write_text(
        template.format(version="3.1.46", uploaded="2026-01-01T00:00:00Z"),
        encoding="UTF-8",
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[tool.uv]\nexclude-newer = "1 week"\n', encoding="UTF-8")
    fresh = _fresh_upload_time()

    def upgrade(cmd, **kwargs):
        """Stand in for `uv lock`: the cooldown holds back the newest release."""
        if "raspberry=0 day" in cmd:
            version, uploaded = "3.1.48", fresh
        else:
            version, uploaded = "3.1.47", "2026-01-02T00:00:00Z"
        lock.write_text(
            template.format(version=version, uploaded=uploaded), encoding="UTF-8"
        )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def advisory(advisory_id: str, version: str, fixed: str) -> VulnerablePackage:
        return VulnerablePackage(
            name="raspberry",
            current_version=version,
            advisory_id=advisory_id,
            advisory_title="Raspberry juice leak under concurrent picking",
            fixed_version=fixed,
            advisory_url=f"https://github.com/advisories/{advisory_id}",
            sources={AdvisorySource.UV_AUDIT},
        )

    def audit(lock_path):
        """Stand in for `uv audit`: each release fixes one more advisory."""
        text = lock_path.read_text(encoding="UTF-8")
        if '"3.1.46"' in text:
            return [
                advisory("GHSA-fruit-1111-aaaa", "3.1.46", "3.1.47"),
                advisory("GHSA-fruit-2222-bbbb", "3.1.46", "3.1.48"),
            ]
        if '"3.1.47"' in text:
            return [advisory("GHSA-fruit-2222-bbbb", "3.1.47", "3.1.48")]
        return []

    with (
        patch("repomatic.deps.audit._run_uv_audit", side_effect=audit),
        patch("repomatic.deps.uv.subprocess.run", side_effect=upgrade) as run,
        patch("repomatic.deps.audit.fetch_release_notes", return_value={}),
    ):
        result = fix_vulnerable_deps(lock)

    assert result.changes == [("raspberry", "3.1.46", "3.1.48")]
    assert run.call_count == 2
    assert "raspberry=0 day" in run.call_args.args[0]
    assert result.remaining == []
    assert "raspberry = " in pyproject.read_text(encoding="UTF-8")


FORKED_LOCK = (
    "[options]\n"
    'exclude-newer-span = "P1W"\n'
    "\n"
    "[[package]]\n"
    'name = "papaya"\n'
    'version = "2.10"\n'
    'sdist = { upload-time = "2026-09-24T00:00:00Z" }\n'
    "\n"
    "[[package]]\n"
    'name = "papaya"\n'
    'version = "4.1.4"\n'
    'sdist = { upload-time = "2026-12-01T00:00:00Z" }\n'
)
"""A lock that holds `papaya` twice, as uv forks it on the Python version.

Every patched `papaya` release needs a newer Python than the project's floor,
so the older Pythons keep the vulnerable `2.10`.
"""


def _papaya_advisory() -> VulnerablePackage:
    """The advisory `uv audit` reports on the `papaya` release of the older Pythons."""
    return VulnerablePackage(
        name="papaya",
        current_version="2.10",
        advisory_id="GHSA-papaya-3333-cccc",
        advisory_title="Papaya seed count overflow",
        fixed_version="3.0.2",
        advisory_url="https://github.com/advisories/GHSA-papaya-3333-cccc",
        sources={AdvisorySource.UV_AUDIT},
    )


def _fresh_upload_time() -> str:
    """An upload time inside the one-week window, as `uv.lock` writes it."""
    return (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_fix_restores_the_lock_when_the_upgrade_fixes_no_advisory(tmp_path):
    """Moving the fork the advisory does not cover is not a fix.

    The lifted upgrade can only move the `papaya` fork of the newer Pythons to
    a release one day old, while the vulnerable `2.10` stays locked. It must
    leave no lock change and no exemption behind.
    """
    lock = tmp_path / "uv.lock"
    lock.write_text(FORKED_LOCK, encoding="UTF-8")
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[tool.uv]\nexclude-newer = "1 week"\n', encoding="UTF-8")
    fresh = _fresh_upload_time()

    def upgrade(cmd, **kwargs):
        """Stand in for `uv lock`: a lifted cooldown moves the other fork."""
        if "papaya=0 day" in cmd:
            lock.write_text(
                FORKED_LOCK.replace('"4.1.4"', '"4.1.5"').replace(
                    "2026-12-01T00:00:00Z", fresh
                ),
                encoding="UTF-8",
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch(
            "repomatic.deps.audit._run_uv_audit",
            side_effect=lambda lock_path: [_papaya_advisory()],
        ),
        patch("repomatic.deps.uv.subprocess.run", side_effect=upgrade),
    ):
        result = fix_vulnerable_deps(lock)

    assert not result.has_fixes
    assert result.remaining == result.vulnerabilities
    assert lock.read_text(encoding="UTF-8") == FORKED_LOCK
    assert "papaya" not in pyproject.read_text(encoding="UTF-8")


def test_fix_upgrades_only_the_packages_it_fixes(tmp_path):
    """A package the upgrade cannot fix gets no bump and no exemption.

    Both fixes are fresh, so the cooldown holds them back. The lifted pass
    moves both packages in one resolution, and only `raspberry` leaves its
    vulnerable version behind. The pass tries again with it alone, and the
    report lists the `papaya` advisory as unfixed.
    """
    original = FORKED_LOCK + (
        "\n"
        "[[package]]\n"
        'name = "raspberry"\n'
        'version = "3.1.46"\n'
        'sdist = { upload-time = "2026-01-01T00:00:00Z" }\n'
    )
    lock = tmp_path / "uv.lock"
    lock.write_text(original, encoding="UTF-8")
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[tool.uv]\nexclude-newer = "1 week"\n', encoding="UTF-8")
    fresh = _fresh_upload_time()

    def raspberry_advisory() -> VulnerablePackage:
        return VulnerablePackage(
            name="raspberry",
            current_version="3.1.46",
            advisory_id="GHSA-fruit-1111-aaaa",
            advisory_title="Raspberry juice leak under concurrent picking",
            fixed_version="3.1.47",
            advisory_url="https://github.com/advisories/GHSA-fruit-1111-aaaa",
            sources={AdvisorySource.UV_AUDIT},
        )

    def upgrade(cmd, **kwargs):
        """Stand in for `uv lock`: move each package whose cooldown it lifts."""
        text = lock.read_text(encoding="UTF-8")
        if "papaya=0 day" in cmd:
            text = text.replace('"4.1.4"', '"4.1.5"')
        if "raspberry=0 day" in cmd:
            text = text.replace('"3.1.46"', '"3.1.47"').replace(
                "2026-01-01T00:00:00Z", fresh
            )
        lock.write_text(text, encoding="UTF-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def audit(lock_path):
        """Stand in for `uv audit`: flag each vulnerable version the lock holds."""
        text = lock_path.read_text(encoding="UTF-8")
        found = []
        if '"2.10"' in text:
            found.append(_papaya_advisory())
        if '"3.1.46"' in text:
            found.append(raspberry_advisory())
        return found

    with (
        patch("repomatic.deps.audit._run_uv_audit", side_effect=audit),
        patch("repomatic.deps.uv.subprocess.run", side_effect=upgrade) as run,
        patch("repomatic.deps.audit.fetch_release_notes", return_value={}),
    ):
        result = fix_vulnerable_deps(lock)

    assert result.changes == [("raspberry", "3.1.46", "3.1.47")]
    # One pass within the cooldown, then two lifted tries.
    assert run.call_count == 3
    cmd = run.call_args.args[0]
    assert "raspberry" in cmd
    assert "papaya" not in cmd
    assert [v.name for v in result.resolved] == ["raspberry"]
    assert [v.name for v in result.remaining] == ["papaya"]
    exemptions = pyproject.read_text(encoding="UTF-8")
    assert "raspberry = " in exemptions
    assert "papaya" not in exemptions
    report = result.render(datetime.now(UTC).date())
    assert (
        report.index("GHSA-fruit-1111-aaaa")
        < report.index("## Unfixed vulnerabilities")
        < report.index("GHSA-papaya-3333-cccc")
    )


def test_fix_restores_an_upgrade_the_version_view_cannot_show(tmp_path):
    """A fix of the fork before the last one leaves no lock change behind.

    The upgrade moves the vulnerable `2.10` of the older Pythons to `2.11`, and
    the advisory goes away. {attr}`~repomatic.deps.lockfile.LockFile.versions`
    still reads the last `papaya`, `4.1.4`, so the report would list no version
    change, and no exemption would hold the fix. The lock is restored, and the
    advisory stays unfixed.
    """
    lock = tmp_path / "uv.lock"
    lock.write_text(FORKED_LOCK, encoding="UTF-8")
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[tool.uv]\nexclude-newer = "1 week"\n', encoding="UTF-8")

    def upgrade(cmd, **kwargs):
        """Stand in for `uv lock`: move the fork of the older Pythons to its fix."""
        lock.write_text(FORKED_LOCK.replace('"2.10"', '"2.11"'), encoding="UTF-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def audit(lock_path):
        """Stand in for `uv audit`: flag `2.10` while the lock holds it."""
        text = lock_path.read_text(encoding="UTF-8")
        return [_papaya_advisory()] if '"2.10"' in text else []

    with (
        patch("repomatic.deps.audit._run_uv_audit", side_effect=audit),
        patch("repomatic.deps.uv.subprocess.run", side_effect=upgrade),
        patch("repomatic.deps.audit.fetch_release_notes", return_value={}),
    ):
        result = fix_vulnerable_deps(lock)

    assert not result.has_fixes
    assert result.remaining == result.vulnerabilities
    assert lock.read_text(encoding="UTF-8") == FORKED_LOCK
    assert "papaya" not in pyproject.read_text(encoding="UTF-8")


def test_run_uv_audit_parses_json(lock_with_raspberry):
    """A recent uv yields JSON that is parsed into records."""
    report = {
        "schema": {"version": "preview"},
        "vulnerabilities": [
            {
                "dependency": {"name": "raspberry", "version": "3.1.46"},
                "id": "PYSEC-2026-1",
                "display_id": "PYSEC-2026-1",
                "summary": "Raspberry juice leak",
                "link": "https://osv.dev/vulnerability/PYSEC-2026-1",
                "fix_versions": ["3.1.47"],
            },
        ],
    }
    # `uv audit` exits non-zero when it finds something.
    audit = SimpleNamespace(returncode=1, stdout=json.dumps(report), stderr="")
    with patch("repomatic.deps.uv.subprocess.run", return_value=audit):
        vulns = _run_uv_audit(lock_with_raspberry)

    assert [v.advisory_id for v in vulns] == ["PYSEC-2026-1"]
    assert vulns[0].fixed_version == "3.1.47"


def test_run_uv_audit_surfaces_why_uv_printed_nothing(lock_with_raspberry):
    """A uv too old to know the JSON flag dies before printing: say why."""
    died = SimpleNamespace(
        returncode=2, stdout="", stderr="error: unexpected argument '--output-format'"
    )
    with (
        patch("repomatic.deps.uv.subprocess.run", return_value=died),
        pytest.raises(RuntimeError, match="unexpected argument"),
    ):
        _run_uv_audit(lock_with_raspberry)


def test_run_uv_audit_raises_on_unknown_schema(lock_with_raspberry):
    """A recent uv emitting an unrecognized schema version fails loud."""
    audit = SimpleNamespace(
        returncode=0, stdout=json.dumps({"schema": {"version": "v2"}}), stderr=""
    )
    with (
        patch("repomatic.deps.uv.subprocess.run", return_value=audit),
        pytest.raises(RuntimeError, match="schema version"),
    ):
        _run_uv_audit(lock_with_raspberry)


@pytest.mark.parametrize(
    ("values", "expected"),
    (
        (["uv-audit", "github-advisories"], list(AdvisorySource)),
        (["github-advisories"], [AdvisorySource.GITHUB_ADVISORIES]),
        (["kiwi", "uv-audit"], [AdvisorySource.UV_AUDIT]),
        ([], []),
    ),
)
def test_advisory_sources_from_config(values, expected):
    """Unknown names drop out, and an empty list stays empty, not "every"."""
    assert AdvisorySource.from_config(values) == expected


def test_vulnerable_package_row_follows_the_columns():
    """The terminal row fills the `audit` columns in their declared order."""
    vuln = VulnerablePackage(
        name="apricot",
        current_version="1.0",
        advisory_id="GHSA-orchard-9999-yyyy",
        advisory_title="Apricot pit cracking",
        fixed_version="",
        advisory_url="",
        sources={AdvisorySource.UV_AUDIT, AdvisorySource.GITHUB_ADVISORIES},
    )
    assert len(vuln.row) == len(AUDIT_HEADER_DEFS)
    assert vuln.row == (
        "apricot",
        "1.0",
        "GHSA-orchard-9999-yyyy",
        "unknown",
        "github-advisories, uv-audit",
    )


@pytest.mark.parametrize(
    ("vulnerable_range", "fixed", "version", "expected"),
    (
        pytest.param(">= 3.1.30, < 3.1.47", "3.1.47", "3.1.46", True, id="inside"),
        pytest.param(">= 3.1.30, < 3.1.47", "3.1.47", "3.1.29", False, id="below"),
        pytest.param("< 3.1.47", "3.1.47", "3.1.47", False, id="fixed"),
        pytest.param("< 3.1.47", "3.1.47", "3.1.47rc1", True, id="pre-release"),
        pytest.param("= 3.1.46", "3.1.47", "3.1.46", True, id="exact"),
        pytest.param("= 3.1.46", "3.1.47", "3.1.45", False, id="other-exact"),
        pytest.param("", "3.1.47", "3.1.46", True, id="no-range"),
        pytest.param("", "3.1.47", "3.1.47", False, id="no-range-fixed"),
        pytest.param("since forever", "3.1.47", "3.1.48", False, id="bad-range"),
        pytest.param("", "3.1.47, 4.0.1", "4.0.1", True, id="bad-fix"),
        pytest.param("< 3.1.47", "3.1.47", "main", True, id="bad-version"),
    ),
)
def test_vulnerable_package_affects(vulnerable_range, fixed, version, expected):
    """A range compares by version order, and a doubt keeps the advisory."""
    vuln = VulnerablePackage(
        name="raspberry",
        current_version="",
        advisory_id="GHSA-fruit-1111-aaaa",
        advisory_title="Raspberry juice leak under concurrent picking",
        fixed_version=fixed,
        advisory_url="",
        vulnerable_range=vulnerable_range,
    )
    assert vuln.affects(version) is expected
