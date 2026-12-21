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

"""Tests for the GitHub Releases API client."""

from __future__ import annotations

import json
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import URLError

import pytest

from repomatic.github.gh import GhCommandError
from repomatic.github.releases import (
    RELEASES_PAGE_SIZE,
    GitHubRelease,
    GitHubReleasesUnavailable,
    ReleaseNotesRequest,
    create_release,
    dev_release_url_and_previous_version,
    edit_release_notes,
    extract_version,
    fetch_github_release_notes,
    get_github_releases,
    get_release_tags,
    release_exists,
    release_review_steps,
    resolve_tag_to_sha,
    root_commit_sha,
    upload_release_files,
)
from repomatic.http import FetchError
from tests.conftest import FakeResponse, notes_file_text


def _release_payload(version: str, date: str = "2026-01-01") -> dict:
    """Build a minimal GitHub release JSON object."""
    return {
        "tag_name": f"v{version}",
        "published_at": f"{date}T00:00:00Z",
        "body": "",
    }


def _paged_urlopen(*bodies: bytes):
    """Patch `urlopen` to serve *bodies* in order, one per pagination request."""
    responses = iter([FakeResponse(body) for body in bodies])
    return patch("repomatic.http.urlopen", side_effect=lambda *a, **kw: next(responses))


def _bypass_cache(monkeypatch):
    """Force cache misses and silently swallow writes."""
    monkeypatch.setattr(
        "repomatic.github.releases.get_cached_response",
        lambda namespace, key, ttl: None,
    )
    monkeypatch.setattr(
        "repomatic.github.releases.store_response",
        lambda namespace, key, data: None,
    )


def test_get_github_releases_single_page(monkeypatch):
    """A single-page fetch returns all releases as a dict."""
    _bypass_cache(monkeypatch)
    body = json.dumps([
        _release_payload("1.1.0", "2026-02-10"),
        _release_payload("1.0.0", "2025-12-01"),
    ]).encode()

    with _paged_urlopen(body, b"[]"):
        result = get_github_releases("https://github.com/user/repo")

    assert result == {
        "1.1.0": GitHubRelease(date="2026-02-10", body=""),
        "1.0.0": GitHubRelease(date="2025-12-01", body=""),
    }


def _full_page(major: int) -> bytes:
    """One page holding as many releases as a page can, all of one major."""
    return json.dumps([
        _release_payload(f"{major}.{minor}.0", "2026-03-01")
        for minor in range(RELEASES_PAGE_SIZE)
    ]).encode()


def test_get_github_releases_multi_page_pagination(monkeypatch):
    """Pagination merges results across pages until a short page."""
    _bypass_cache(monkeypatch)
    page_2 = json.dumps([_release_payload("1.0.0", "2026-01-01")]).encode()

    with _paged_urlopen(_full_page(2), page_2) as mock_urlopen:
        result = get_github_releases("https://github.com/user/repo")

    assert len(result) == RELEASES_PAGE_SIZE + 1
    assert "1.0.0" in result
    assert mock_urlopen.call_count == 2


def test_get_github_releases_stops_on_a_short_page(monkeypatch):
    """A page shorter than a full one is the last: no empty page is fetched."""
    _bypass_cache(monkeypatch)
    page = json.dumps([_release_payload("1.0.0", "2026-01-01")]).encode()

    with _paged_urlopen(page, b"[]") as mock_urlopen:
        get_github_releases("https://github.com/user/repo")

    assert mock_urlopen.call_count == 1


def test_release_maps_leave_drafts_out(monkeypatch):
    """A draft reads as absent, whatever token can see it."""
    _bypass_cache(monkeypatch)
    page = json.dumps([
        {**_release_payload("1.1.0.dev0", "2026-02-10"), "draft": True},
        _release_payload("1.0.0", "2026-01-01"),
    ]).encode()

    with _paged_urlopen(page):
        tags = get_release_tags("https://github.com/user/repo")

    assert set(tags) == {"v1.0.0"}


def test_get_github_releases_strips_the_tag_prefix(monkeypatch):
    """Only `v`-prefixed tags count, keyed by their bare version."""
    fake = {
        "v1.0.0": GitHubRelease(date="2026-01-01", body="notes"),
        "lychee-v0.24.0": GitHubRelease(date="2026-02-01", body="other scheme"),
    }
    with patch("repomatic.github.releases.get_release_tags", return_value=fake):
        assert get_github_releases("https://github.com/user/repo") == {
            "1.0.0": GitHubRelease(date="2026-01-01", body="notes")
        }


def test_force_refresh_skips_the_cached_map(monkeypatch):
    """A forced refresh reads the API even when a cached map is fresh."""
    cached = json.dumps({"v0.1.0": {"date": "2025-01-01", "body": ""}}).encode()
    monkeypatch.setattr(
        "repomatic.github.releases.get_cached_response",
        lambda namespace, key, ttl: cached,
    )
    monkeypatch.setattr(
        "repomatic.github.releases.store_response", lambda namespace, key, data: None
    )
    page = json.dumps([_release_payload("1.0.0", "2026-01-01")]).encode()

    assert set(get_release_tags("https://github.com/user/repo")) == {"v0.1.0"}
    with _paged_urlopen(page):
        tags = get_release_tags("https://github.com/user/repo", force_refresh=True)
    assert set(tags) == {"v1.0.0"}


@pytest.mark.parametrize(
    "cached",
    (
        pytest.param(b"not json", id="not-json"),
        pytest.param(
            json.dumps({"v0.1.0": {"date": "2025-01-01"}}).encode(), id="no-body"
        ),
        pytest.param(json.dumps({"v0.1.0": "papaya"}).encode(), id="not-a-mapping"),
        pytest.param(json.dumps(["v0.1.0"]).encode(), id="a-list"),
    ),
)
def test_corrupt_cached_map_falls_through_to_the_api(monkeypatch, cached):
    """A cached map that does not decode is fetched again, not trusted."""
    monkeypatch.setattr(
        "repomatic.github.releases.get_cached_response",
        lambda namespace, key, ttl: cached,
    )
    monkeypatch.setattr(
        "repomatic.github.releases.store_response", lambda namespace, key, data: None
    )
    page = json.dumps([_release_payload("1.0.0", "2026-01-01")]).encode()

    with _paged_urlopen(page):
        tags = get_release_tags("https://github.com/user/repo")
    assert set(tags) == {"v1.0.0"}


def test_get_github_releases_empty_repo(monkeypatch):
    """A repo with no releases returns an empty dict (not an exception)."""
    _bypass_cache(monkeypatch)
    with patch(
        "repomatic.http.urlopen",
        return_value=FakeResponse(b"[]"),
    ):
        result = get_github_releases("https://github.com/user/repo")

    assert result == {}


def test_get_github_releases_raises_on_url_error(monkeypatch):
    """A URLError on the first page raises GitHubReleasesUnavailable.

    Distinguishes "we don't know" from "no releases" — the legacy
    behavior returned `{}` for both, which let transient API failures
    silently rewrite the changelog.
    """
    _bypass_cache(monkeypatch)
    with (
        patch(
            "repomatic.http.urlopen",
            side_effect=URLError("502 Bad Gateway"),
        ),
        pytest.raises(GitHubReleasesUnavailable) as exc_info,
    ):
        get_github_releases("https://github.com/user/repo")
    assert "user/repo" in str(exc_info.value)


def test_get_github_releases_retries_incomplete_read(monkeypatch):
    """A truncated page body is retried before the lookup fails."""
    _bypass_cache(monkeypatch)
    page_1 = json.dumps([_release_payload("1.0.0", "2026-01-01")]).encode()
    with (
        patch(
            "repomatic.http.urlopen",
            side_effect=[
                IncompleteRead(b""),
                FakeResponse(page_1),
                FakeResponse(b"[]"),
            ],
        ),
        patch("repomatic.http.sleep"),
    ):
        result = get_github_releases("https://github.com/user/repo")
    assert set(result) == {"1.0.0"}


def test_get_github_releases_raises_on_persistent_incomplete_read(monkeypatch):
    """A page truncated on every retry raises GitHubReleasesUnavailable."""
    _bypass_cache(monkeypatch)
    with (
        patch(
            "repomatic.http.urlopen",
            side_effect=IncompleteRead(b""),
        ),
        patch("repomatic.http.sleep"),
        pytest.raises(GitHubReleasesUnavailable) as exc_info,
    ):
        get_github_releases("https://github.com/user/repo")
    assert "user/repo" in str(exc_info.value)


def test_get_github_releases_raises_on_partial_pagination(monkeypatch):
    """A URLError on a later page raises rather than silently truncating.

    This is the failure mode behind kdeldycke/click-extra#1702: page 1
    succeeded, page 2 timed out, the legacy `break` returned the partial
    page-1 result, and the caller treated every missing version as
    "no GitHub release exists."
    """
    _bypass_cache(monkeypatch)
    responses = iter([FakeResponse(_full_page(3))])
    fail_after_first = [False]

    def fake_urlopen(*args, **kwargs):
        if fail_after_first[0]:
            raise URLError("timeout on page 2")
        fail_after_first[0] = True
        return next(responses)

    with (
        patch("repomatic.http.urlopen", side_effect=fake_urlopen),
        pytest.raises(GitHubReleasesUnavailable) as exc_info,
    ):
        get_github_releases("https://github.com/user/repo")
    assert "page 2" in str(exc_info.value)


def test_get_github_releases_raises_on_timeout(monkeypatch):
    """A TimeoutError surfaces as GitHubReleasesUnavailable."""
    _bypass_cache(monkeypatch)
    with (
        patch(
            "repomatic.http.urlopen",
            side_effect=TimeoutError("read timed out"),
        ),
        pytest.raises(GitHubReleasesUnavailable),
    ):
        get_github_releases("https://github.com/user/repo")


def test_get_github_releases_raises_on_invalid_json(monkeypatch):
    """An unparsable response surfaces as GitHubReleasesUnavailable."""
    _bypass_cache(monkeypatch)
    with (
        patch(
            "repomatic.http.urlopen",
            return_value=FakeResponse(b"not json"),
        ),
        pytest.raises(GitHubReleasesUnavailable),
    ):
        get_github_releases("https://github.com/user/repo")


def test_get_github_releases_malformed_url_returns_empty():
    """A URL with no `owner/repo` segment returns an empty dict.

    This is a caller-level bug, not an API failure: nothing to fetch and
    nothing to gate against, so the legacy "return empty" behavior is
    preserved.
    """
    assert get_github_releases("not-a-url") == {}


# ---------------------------------------------------------------------------
# Tag-version extraction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "pattern", "expected"),
    [
        ("v1.7.12", None, "1.7.12"),
        ("1.7.12", None, "1.7.12"),
        ("lychee-v0.24.2", r"^lychee-v(?P<version>.+)$", "0.24.2"),
        ("@biomejs/biome@2.5.0", r"^@biomejs/biome@(?P<version>.+)$", "2.5.0"),
        ("nope", r"^lychee-v(?P<version>.+)$", None),
    ],
)
def test_extract_version(tag, pattern, expected):
    assert extract_version(tag, pattern) == expected


# ---------------------------------------------------------------------------
# Range-to-release-notes fetch
# ---------------------------------------------------------------------------


def test_fetch_github_release_notes_filters_range_and_sorts():
    fake = {
        "v1.0.0": GitHubRelease(date="2026-01-01", body="old"),  # == old: excluded.
        "v1.1.0": GitHubRelease(date="2026-02-01", body="notes 1.1"),
        "v1.2.0": GitHubRelease(date="2026-03-01", body="notes 1.2"),
        "v1.3.0": GitHubRelease(date="2026-04-01", body="too new"),  # > new: excluded.
    }
    with patch("repomatic.github.releases.get_release_tags", return_value=fake):
        notes = fetch_github_release_notes([
            ReleaseNotesRequest(
                "checkout", "https://github.com/actions/checkout", "1.0.0", "1.2.0"
            )
        ])
    repo_url, versions = notes["checkout"]
    assert repo_url == "https://github.com/actions/checkout"
    # Only the half-open range (1.0.0, 1.2.0], oldest first.
    assert [tag for tag, _ in versions] == ["v1.1.0", "v1.2.0"]


def test_fetch_github_release_notes_skips_empty_bodies():
    fake = {"v2.0.0": GitHubRelease(date="2026-02-01", body="")}
    with patch("repomatic.github.releases.get_release_tags", return_value=fake):
        notes = fetch_github_release_notes([
            ReleaseNotesRequest("x", "https://github.com/o/x", "1.0.0", "2.0.0")
        ])
    assert notes == {}


def test_fetch_github_release_notes_graceful_when_unavailable():
    with patch(
        "repomatic.github.releases.get_release_tags",
        side_effect=GitHubReleasesUnavailable("boom"),
    ):
        notes = fetch_github_release_notes([
            ReleaseNotesRequest("x", "https://github.com/o/x", "1.0.0", "2.0.0")
        ])
    assert notes == {}


def test_fetch_github_release_notes_honors_tag_pattern():
    fake = {
        "lychee-v0.24.0": GitHubRelease(date="2026-02-01", body="notes"),
        "lychee-v0.25.0": GitHubRelease(date="2026-03-01", body="too new"),
    }
    with patch("repomatic.github.releases.get_release_tags", return_value=fake):
        notes = fetch_github_release_notes([
            ReleaseNotesRequest(
                "lychee",
                "https://github.com/lycheeverse/lychee",
                "0.23.0",
                "0.24.0",
                r"^lychee-v(?P<version>.+)$",
            )
        ])
    _repo, versions = notes["lychee"]
    assert [tag for tag, _ in versions] == ["lychee-v0.24.0"]


# --- edit_release_notes() ---


def test_edit_release_notes_success():
    """Edits an existing release, title included, and returns True."""
    notes: list[str] = []
    with patch(
        "repomatic.github.releases.run_gh_command",
        side_effect=lambda args: notes.append(notes_file_text(args)),
    ) as mock_gh:
        result = edit_release_notes(
            "v6.1.1.dev0", "user/repo", "body", title="6.1.1.dev0"
        )

    assert result is True
    mock_gh.assert_called_once()
    args = mock_gh.call_args.args[0]
    assert args[:6] == [
        "release",
        "edit",
        "v6.1.1.dev0",
        "--repo",
        "user/repo",
        "--notes-file",
    ]
    assert args[7:] == ["--title", "6.1.1.dev0"]
    assert notes == ["body"]
    assert not Path(args[6]).exists()


def test_edit_release_notes_keeps_title():
    """Without a title, only the notes are replaced."""
    with patch("repomatic.github.releases.run_gh_command") as mock_gh:
        assert edit_release_notes("v1.2.3", "user/repo", "body") is True

    assert "--title" not in mock_gh.call_args.args[0]


@pytest.mark.parametrize(
    "error",
    (
        GhCommandError("release not found"),
        GhCommandError("gh: Not Found (HTTP 404)"),
    ),
)
def test_edit_release_notes_not_found(error):
    """Returns False when the release does not exist."""
    with patch("repomatic.github.releases.run_gh_command", side_effect=error):
        assert edit_release_notes("v1.2.3", "user/repo", "body") is False


def test_edit_release_notes_raises_on_a_transient_failure():
    """A failure other than an absence is raised, never read as one.

    A caller treating it as "no such release" would create a second release
    for the same tag.
    """
    with (
        patch(
            "repomatic.github.releases.run_gh_command",
            side_effect=GhCommandError("gh: Server Error (HTTP 502)"),
        ),
        pytest.raises(GhCommandError, match="502"),
    ):
        edit_release_notes("v1.2.3", "user/repo", "body")


# --- release_exists(), create_release() and upload_release_files() ---


@pytest.mark.parametrize(
    ("side_effect", "expected"),
    (
        pytest.param(['{"tagName": "v1.2.3"}'], True, id="found"),
        pytest.param([GhCommandError("release not found")], False, id="missing"),
    ),
)
def test_release_exists(side_effect, expected):
    with patch(
        "repomatic.github.releases.run_gh_command", side_effect=side_effect
    ) as mock_gh:
        assert release_exists("v1.2.3", "user/repo") is expected
    mock_gh.assert_called_once_with([
        "release",
        "view",
        "v1.2.3",
        "--repo",
        "user/repo",
        "--json",
        "tagName",
    ])


def test_release_exists_raises_on_a_transient_failure():
    """A failed lookup is no absence: reading it as one duplicates the release."""
    with (
        patch(
            "repomatic.github.releases.run_gh_command",
            side_effect=GhCommandError("gh: Server Error (HTTP 502)"),
        ),
        pytest.raises(GhCommandError, match="502"),
    ):
        release_exists("v1.2.3", "user/repo")


def test_create_release_creates_a_draft_with_its_assets(tmp_path):
    wheel = tmp_path / "papaya-1.2.3-py3-none-any.whl"
    notes: list[str] = []

    def gh(args: list[str], **kwargs: bool) -> str:
        if args[:2] != ["release", "create"]:
            raise GhCommandError("release not found")
        notes.append(notes_file_text(args))
        return ""

    with patch("repomatic.github.releases.run_gh_command", side_effect=gh) as mock_gh:
        created = create_release(
            "v1.2.3", "user/repo", target="abc123", notes="Notes.", files=[wheel]
        )
    assert created is True
    args = mock_gh.call_args.args[0]
    assert args[:11] == [
        "release",
        "create",
        "v1.2.3",
        "--draft",
        "--target",
        "abc123",
        "--title",
        "v1.2.3",
        "--repo",
        "user/repo",
        "--notes-file",
    ]
    assert args[12:] == [str(wheel)]
    assert notes == ["Notes."]
    assert not Path(args[11]).exists()
    assert mock_gh.call_args.kwargs == {"transfer": True}


def test_create_release_leaves_an_existing_release_alone():
    """A re-run finds the release its first attempt created."""
    with patch(
        "repomatic.github.releases.run_gh_command", return_value='{"tagName": "v1"}'
    ) as mock_gh:
        created = create_release("v1.2.3", "user/repo", target="abc123", notes="")
    assert created is False
    assert mock_gh.call_count == 1


def test_upload_release_files_replaces_same_named_assets(tmp_path):
    files = [tmp_path / "papaya-linux-x64.bin", tmp_path / "papaya.zip"]
    with patch("repomatic.github.releases.run_gh_command") as mock_gh:
        upload_release_files("v1.2.3", "user/repo", files)
    mock_gh.assert_called_once_with(
        [
            "release",
            "upload",
            "v1.2.3",
            *map(str, files),
            "--repo",
            "user/repo",
            "--clobber",
        ],
        transfer=True,
    )


def test_upload_release_files_without_files_calls_nothing():
    with patch("repomatic.github.releases.run_gh_command") as mock_gh:
        upload_release_files("v1.2.3", "user/repo", [])
    mock_gh.assert_not_called()


def _asset_payload(
    tag: str,
    *,
    draft: bool = False,
    prerelease: bool = False,
    html_url: str = "",
    date: str = "2026-01-01",
) -> dict:
    """Build a minimal release JSON object for get_releases_with_assets."""
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "html_url": html_url,
        "published_at": f"{date}T00:00:00Z",
        "created_at": f"{date}T00:00:00Z",
        "assets": [],
        "body": "",
    }


DRAFTS_URL = "https://github.com/user/repo/releases/tag"
"""Base of the URL a draft release lives at before it gets a tag."""


@pytest.mark.parametrize(
    ("releases", "version", "expected"),
    (
        pytest.param(
            [
                _asset_payload(
                    "v1.2.3.dev0",
                    draft=True,
                    prerelease=True,
                    html_url=f"{DRAFTS_URL}/untagged-deadbeef",
                ),
                _asset_payload("v1.2.2"),
                _asset_payload("v1.2.1"),
            ],
            "1.2.3",
            (f"{DRAFTS_URL}/untagged-deadbeef", "1.2.2"),
            id="resolves-both",
        ),
        # A `.dev1` draft matches by release segment. The pre-release `v3.0.0`,
        # a tag that is no version and a draft of another version are skipped.
        pytest.param(
            [
                _asset_payload("v3.0.0", prerelease=True, html_url="rc-ignored"),
                _asset_payload("nightly"),
                _asset_payload(
                    "v2.5.0.dev1",
                    draft=True,
                    prerelease=True,
                    html_url=f"{DRAFTS_URL}/untagged-feed",
                ),
                _asset_payload(
                    "v2.4.1.dev0",
                    draft=True,
                    prerelease=True,
                    html_url=f"{DRAFTS_URL}/untagged-other",
                ),
                _asset_payload("v2.4.0"),
            ],
            "2.5.0",
            (f"{DRAFTS_URL}/untagged-feed", "2.4.0"),
            id="matches-release-segment",
        ),
        pytest.param(
            [_asset_payload("v2.0.0"), _asset_payload("v1.9.0")],
            "2.1.0",
            (None, "2.0.0"),
            id="no-draft",
        ),
        pytest.param(
            [
                _asset_payload(
                    "v1.0.0.dev0",
                    draft=True,
                    prerelease=True,
                    html_url=f"{DRAFTS_URL}/untagged-cafe",
                )
            ],
            "1.0.0",
            (f"{DRAFTS_URL}/untagged-cafe", None),
            id="first-release",
        ),
    ),
)
def test_dev_release_url_and_previous_version(releases, version, expected):
    """One fetch yields the draft dev URL and the highest final version."""
    with _paged_urlopen(json.dumps(releases).encode(), b"[]"):
        assert (
            dev_release_url_and_previous_version(
                "https://github.com/user/repo", version
            )
            == expected
        )


def test_dev_release_url_and_previous_version_unavailable(monkeypatch):
    """An API failure raises, so no caller reads it as a first release."""

    def _raise(repo_url):
        raise GitHubReleasesUnavailable("boom")

    monkeypatch.setattr("repomatic.github.releases.get_releases_with_assets", _raise)

    with pytest.raises(GitHubReleasesUnavailable):
        dev_release_url_and_previous_version("https://github.com/user/repo", "1.0.0")


# --- release_review_steps() ---


def test_release_review_steps(monkeypatch):
    """Review steps embed the draft dev URL and the previous-version compare link."""
    monkeypatch.setattr(
        "repomatic.github.releases.dev_release_url_and_previous_version",
        lambda repo_url, version: (
            "https://github.com/owner/repo/releases/tag/untagged-abc",
            "1.2.2",
        ),
    )

    dev_review, changes_review = release_review_steps(
        "https://github.com/owner/repo", "1.2.3"
    )

    assert dev_review == (
        "1. Review the [`v1.2.3.dev0` GitHub release]"
        "(https://github.com/owner/repo/releases/tag/untagged-abc)\n"
    )
    assert changes_review == (
        "1. Review the full changes: [`v1.2.2...main`]"
        "(https://github.com/owner/repo/compare/v1.2.2...main)\n"
    )


def test_release_review_steps_partial(monkeypatch):
    """Each step is omitted independently when its release data is missing."""
    monkeypatch.setattr(
        "repomatic.github.releases.dev_release_url_and_previous_version",
        lambda repo_url, version: (None, "1.2.2"),
    )

    dev_review, changes_review = release_review_steps(
        "https://github.com/owner/repo", "1.2.3"
    )

    assert dev_review == ""
    assert "v1.2.2...main" in changes_review


ROOT_SHA = "c" * 40
"""The root commit of the histories a first release reads."""


@pytest.mark.parametrize("repo_url", ("https://github.com/owner/repo", "", None))
def test_release_review_steps_unavailable(monkeypatch, repo_url):
    """Both steps collapse to empty strings when the releases cannot be read.

    A failed lookup never falls back to the root commit: it cannot tell a first
    release from a repository whose releases did not load.
    """

    def _raise(repo_url, version):
        raise GitHubReleasesUnavailable("boom")

    root_lookup = Mock(return_value=ROOT_SHA)
    monkeypatch.setattr(
        "repomatic.github.releases.dev_release_url_and_previous_version", _raise
    )
    monkeypatch.setattr("repomatic.github.releases.root_commit_sha", root_lookup)

    assert release_review_steps(repo_url, "1.2.3") == ("", "")
    root_lookup.assert_not_called()


@pytest.mark.parametrize(
    ("root_sha", "expected"),
    (
        pytest.param(
            ROOT_SHA,
            "1. Review the full changes: "
            f"[`ccccccc`](https://github.com/owner/repo/commit/{ROOT_SHA}) and "
            "[`ccccccc...main`]"
            f"(https://github.com/owner/repo/compare/{ROOT_SHA}...main)\n",
            id="root-found",
        ),
        pytest.param(None, "", id="root-not-found"),
    ),
)
def test_release_review_steps_first_release(monkeypatch, root_sha, expected):
    """A first release links its root commit, then the comparison from it."""
    root_lookup = Mock(return_value=root_sha)
    monkeypatch.setattr(
        "repomatic.github.releases.dev_release_url_and_previous_version",
        lambda repo_url, version: (None, None),
    )
    monkeypatch.setattr("repomatic.github.releases.root_commit_sha", root_lookup)

    assert release_review_steps("https://github.com/owner/repo", "0.1.0") == (
        "",
        expected,
    )
    root_lookup.assert_called_once_with("https://github.com/owner/repo", "main")


# --- root_commit_sha() ---


LAST_PAGE_URL = (
    "https://api.github.com/repositories/1/commits?sha=main&per_page=1&page=52"
)
"""The last page that the `Link` header of a commit listing names."""

LAST_PAGE_LINK = f'<{LAST_PAGE_URL}>; rel="next", <{LAST_PAGE_URL}>; rel="last"'
"""The `Link` header of the first page of a listing two pages long or more."""


def _commit_page(sha: str, *parents: str) -> bytes:
    """One page of a commit listing, holding the commit *sha*."""
    return json.dumps([
        {"sha": sha, "parents": [{"sha": parent} for parent in parents]}
    ]).encode()


def _commits_answer(answer: tuple[bytes, str] | Exception) -> object:
    """The answer of `urlopen` to one request: a page and its `Link`, or an error."""
    if isinstance(answer, Exception):
        return answer
    body, link = answer
    return FakeResponse(body, headers={"Link": link} if link else None)


@pytest.mark.parametrize(
    ("repo_url", "answers", "expected"),
    (
        pytest.param(
            "https://github.com/user/repo",
            [
                (_commit_page("f" * 40, "e" * 40), LAST_PAGE_LINK),
                (_commit_page(ROOT_SHA), ""),
            ],
            ROOT_SHA,
            id="last-page",
        ),
        pytest.param(
            "https://github.com/user/repo",
            [(_commit_page(ROOT_SHA), "")],
            ROOT_SHA,
            id="single-commit",
        ),
        # A commit dated before the root takes the last page: it is no root.
        pytest.param(
            "https://github.com/user/repo",
            [
                (_commit_page("f" * 40, "e" * 40), LAST_PAGE_LINK),
                (_commit_page("d" * 40, "e" * 40), ""),
            ],
            None,
            id="backdated-commit",
        ),
        pytest.param(
            "https://github.com/user/repo", [(b"[]", "")], None, id="empty-listing"
        ),
        pytest.param(
            "https://github.com/user/repo", [(b"<html>", "")], None, id="unparsable"
        ),
        pytest.param(
            "https://github.com/user/repo",
            [URLError("offline")],
            None,
            id="network-error",
        ),
        pytest.param("https://example.com/orchard", [], None, id="not-on-github"),
    ),
)
def test_root_commit_sha(repo_url, answers, expected):
    """The last page of a listing of one commit per page holds the root commit."""
    responses = [_commits_answer(answer) for answer in answers]
    with patch("repomatic.http.urlopen", side_effect=responses) as urlopen:
        assert root_commit_sha(repo_url, "main") == expected

    pages = (
        "https://api.github.com/repos/user/repo/commits?sha=main&per_page=1",
        LAST_PAGE_URL,
    )
    requested = tuple(call.args[0].full_url for call in urlopen.call_args_list)
    assert requested == pages[: len(answers)]


@pytest.mark.parametrize(
    ("repo_url", "answers", "expected"),
    (
        pytest.param(
            "https://github.com/user/repo",
            [{"object": {"type": "commit", "sha": "c" * 40}}],
            "c" * 40,
            id="lightweight-tag",
        ),
        pytest.param(
            "https://github.com/user/repo",
            [
                {"object": {"type": "tag", "sha": "d" * 40}},
                {"object": {"type": "commit", "sha": "c" * 40}},
            ],
            "c" * 40,
            id="annotated-tag",
        ),
        pytest.param(
            "https://github.com/user/repo", [{"object": {}}], None, id="no-object"
        ),
        pytest.param(
            "https://github.com/user/repo",
            [FetchError("HTTP 404: Not Found", status=404)],
            None,
            id="missing-tag",
        ),
        pytest.param(
            "https://github.com/user/repo",
            [
                {"object": {"type": "tag", "sha": "d" * 40}},
                FetchError("HTTP 502: Bad Gateway", status=502),
            ],
            None,
            id="tag-object-unreachable",
        ),
        pytest.param("https://example.com/orchard", [], None, id="not-on-github"),
    ),
)
def test_resolve_tag_to_sha(monkeypatch, repo_url, answers, expected):
    """A tag resolves to its commit, one more lookup away for an annotated tag."""
    get_json = Mock(side_effect=answers)
    monkeypatch.setattr("repomatic.github.releases.get_json", get_json)

    assert resolve_tag_to_sha(repo_url, "v1.2.3") == expected
    assert get_json.call_count == len(answers)


RANGE_RELEASES = {
    "v1.0.0": GitHubRelease(date="2026-01-01", body="notes 1.0.0"),
    "v1.1.0": GitHubRelease(date="2026-02-01", body="notes 1.1.0"),
    "v1.2.0": GitHubRelease(date="2026-03-01", body="notes 1.2.0"),
    "v1.3.0rc1": GitHubRelease(date="2026-04-01", body="notes 1.3.0rc1"),
    "v1.3.0": GitHubRelease(date="2026-05-01", body="notes 1.3.0"),
    "v2.0.0b1": GitHubRelease(date="2026-06-01", body="notes 2.0.0b1"),
}
"""Releases of one repository, two pre-releases among them."""


@pytest.mark.parametrize(
    ("request_", "expected"),
    (
        pytest.param(
            ReleaseNotesRequest("fig", "https://github.com/o/fig", "1.0.0", "1.3.0"),
            ["v1.1.0", "v1.2.0", "v1.3.0"],
            id="pre-release-inside",
        ),
        pytest.param(
            ReleaseNotesRequest("fig", "https://github.com/o/fig", "1.3.0", "2.0.0b1"),
            ["v2.0.0b1"],
            id="pre-release-adopted",
        ),
        pytest.param(
            ReleaseNotesRequest(
                "fig",
                "https://github.com/o/fig",
                "1.0.0",
                "1.3.0",
                skip=frozenset({"1.2.0"}),
            ),
            ["v1.1.0", "v1.3.0"],
            id="skipped",
        ),
        pytest.param(
            ReleaseNotesRequest("fig", "https://github.com/o/fig", "", "1.2.0"),
            ["v1.2.0"],
            id="new-dependency",
        ),
    ),
)
def test_fetch_github_release_notes_covers_the_bump(request_, expected):
    """A bump shows the notes of the releases it covers, and of no others.

    Pre-releases inside the range are left out: the sweep never adopts one, so
    the bump never stood on it. The adopted version is kept whatever it is.
    """
    with patch(
        "repomatic.github.releases.get_release_tags", return_value=RANGE_RELEASES
    ):
        notes = fetch_github_release_notes([request_])
    _repo, versions = notes["fig"]
    assert [tag for tag, _body in versions] == expected
