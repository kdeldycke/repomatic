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
"""PyPI API client for package metadata lookups.

Domain-specific query functions, over the shared client of {mod}`repomatic.http`,
used by {mod}`repomatic.lint_changelog` (release dates, yanked status),
{mod}`repomatic.deps.pins` (release candidates),
{mod}`repomatic.deps.report` (source repository discovery for release notes)
and {mod}`repomatic.init.local_edits` (the wheel of a release).
Also the home of what counts as the public index at all
({data}`PYPI_INDEX_HOSTS`), which the shippability gate reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import sleep
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit

from .github.urls import parse_github_repo
from .http import get_cached_json, get_json_soft
from .humanize import parse_iso_datetime
from .versions import safe_version

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from pathlib import Path
    from typing import Any

    from packaging.version import Version

PYPI_INDEX_HOSTS = frozenset({"pypi.org", "www.pypi.org"})
"""Hosts a package may be resolved from and still count as published.

Anything else is a private index, a staging index (TestPyPI lives on
`test.pypi.org`, deliberately absent) or a proxy: a user running
`pip install` or `uvx` against the default index reaches none of them, so a
dependency pinned there is no more installable than one pinned to a git
branch.
"""


def is_pypi_url(url: str) -> bool:
    """Whether *url* points at the public Python Package Index.

    :param url: An index or registry URL.
    :return: `True` when its host is one of {data}`PYPI_INDEX_HOSTS`.
    """
    return urlsplit(url).hostname in PYPI_INDEX_HOSTS


PYPI_API_URL = "https://pypi.org/pypi/{package}/json"
"""PyPI JSON API URL for fetching all release metadata for a package."""

PYPI_TTL = 86_400
"""Seconds a cached PyPI metadata response stays fresh.

PyPI metadata changes when new versions are published. A day avoids
redundant API calls while keeping data reasonably current.
"""

PYPI_PACKAGE_URL = "https://pypi.org/project/{package}/"
"""PyPI project homepage URL for a package (no version pinned)."""

PYPI_PROJECT_URL = "https://pypi.org/project/{package}/{version}/"
"""PyPI project page URL for a specific version."""

PYPI_VERSION_API_URL = "https://pypi.org/pypi/{package}/{version}/json"
"""PyPI JSON API URL for the metadata of one version of a package."""

SDIST_SUFFIX = ".tar.gz"
"""Extension of a source distribution, after its `{name}-{version}` stem."""

PROPAGATION_ATTEMPTS = 20
"""Lookups {func}`wait_for_release` makes before it gives up."""

PROPAGATION_DELAY = 15
"""Seconds {func}`wait_for_release` waits between two lookups.

With {data}`PROPAGATION_ATTEMPTS`, the wait lasts about five minutes, which
covers the propagation delay of PyPI's index and CDN.
"""

PYPI_SIMPLE_URL = "https://pypi.org/simple/{package}/"
"""PyPI Simple API page of a package, which lists every file of every release."""

PYPI_SIMPLE_JSON = "application/vnd.pypi.simple.v1+json"
"""Media type of the JSON form of the Simple API, from
[PEP 691](https://peps.python.org/pep-0691/).

In that form, each file carries a `provenance` key, from
[PEP 740](https://peps.python.org/pep-0740/): the {data}`PYPI_PROVENANCE_URL`
of its attestations, or `null` for a file uploaded without any. The JSON API
has no such key, so this is the one request that answers for every file of a
release.
"""

PYPI_PROVENANCE_URL = (
    "https://pypi.org/integrity/{package}/{version}/{filename}/provenance"
)
"""PyPI integrity API endpoint exposing PEP 740 attestation bundles for a file.

The response includes a `publisher` object per bundle that names the OIDC
identity used to upload (kind, repository, workflow filename, environment).
This is the only public surface where the OIDC `job_workflow_ref` claim is
observable: project-level Trusted Publisher settings live behind the owner-only
`/manage/project/<name>/settings/publishing/` page.
"""

PYPI_TRUSTED_PUBLISHER_SETTINGS_URL = (
    "https://pypi.org/manage/project/{package}/settings/publishing/"
)
"""Owner-only page where Trusted Publisher entries are registered."""

PYPI_TRUSTED_PUBLISHER_WORKFLOW = "release.yaml"
"""Workflow filename each downstream registers as the Trusted Publisher.

The caller-side `publish-pypi` job is appended to `release.yaml` in every
downstream repo (reshaped from the canonical entry by
`repomatic.github.workflow_sync._render_publish_pypi_job`), and the composite
action it invokes inherits the calling job's OIDC context. The OIDC
`job_workflow_ref` claim therefore names this file: that is what the PyPI
Trusted Publisher entry must match.
"""


def pypi_trusted_publisher_settings_url(
    package: str,
    *,
    owner: str | None = None,
    repository: str | None = None,
    workflow_filename: str | None = None,
    environment: str | None = None,
) -> str:
    """Build the PyPI Trusted Publisher settings page URL for a project.

    Without keyword arguments, returns the bare settings URL. When any GitHub
    publisher field is provided, appends the query string PyPI's settings page
    consumes to activate the GitHub tab and pre-populate the form: see the
    `manage_project_oidc_publishers_prefill` view in
    [pypi/warehouse](https://github.com/pypi/warehouse/blob/main/warehouse/manage/views/oidc_publishers.py).

    :param package: PyPI project name.
    :param owner: GitHub owner (user or org) prefilled in the form.
    :param repository: GitHub repository name prefilled in the form.
    :param workflow_filename: Workflow filename prefilled in the form (e.g.,
        {data}`PYPI_TRUSTED_PUBLISHER_WORKFLOW`).
    :param environment: GitHub Actions environment name prefilled in the form.
    :return: The settings URL, optionally with a `?provider=github&…` suffix.
    """
    base = PYPI_TRUSTED_PUBLISHER_SETTINGS_URL.format(package=package)
    fields = {
        "owner": owner,
        "repository": repository,
        "workflow_filename": workflow_filename,
        "environment": environment,
    }
    prefill = {key: value for key, value in fields.items() if value}
    if not prefill:
        return base
    # `provider=github` selects the GitHub tab and routes the remaining
    # parameters to the GitHub publisher form.
    query = urlencode({"provider": "github", **prefill})
    return f"{base}?{query}"


# Keys in PyPI `project_urls` that typically point to a changelog, checked in
# priority order. Lowercase, because they are looked up in a lowercased index
# of the project's own keys: see the note on `_SOURCE_URL_KEYS`.
_CHANGELOG_URL_KEYS = (
    "changelog",
    "changes",
    "change log",
    "release notes",
    "history",
)

# Keys in PyPI `project_urls` that typically point to a GitHub repository,
# checked in priority order. Matched case-insensitively: PyPI preserves whatever
# spelling the project wrote, so `Homepage`, `homepage` and `HomePage` all occur
# in the wild and a case-sensitive miss silently falls through to the scan below,
# which would happily return a Bug Tracker URL.
_SOURCE_URL_KEYS = (
    "source",
    "source code",
    "repository",
    "code",
    "homepage",
)


def _fetch_json(package: str, *, force_refresh: bool = False) -> dict[str, Any] | None:
    """Fetch the full JSON metadata for a PyPI package.

    Results are cached under the `pypi` namespace, fresh for
    {data}`PYPI_TTL` seconds.

    ```{caution}
    Within that TTL a cached snapshot taken before a release was published
    reports that release as missing, which is indistinguishable from "never
    published" at this layer. A caller about to act on an *absence* around
    release time wants *force_refresh*: see
    {func}`repomatic.lint_changelog.lint_changelog_dates`, which re-confirms live
    before it reports or records a release as missing.
    ```

    ```{warning}
    Returns `None` for every failure mode: HTTP 4xx/5xx, network error,
    timeout, JSON parse error. Callers cannot tell "package not on PyPI"
    apart from "transient API failure" from this signal alone. Even if
    this helper preserved the HTTP status, a `404` from
    `/pypi/<name>/json` is not authoritative either — Warehouse 404s
    registered projects with no releases, and registered names can
    appear in the `simple` / `list_packages` indexes while still 404'ing
    on the JSON endpoint (see
    [pypi/warehouse#1388](https://github.com/pypi/warehouse/issues/1388)
    and
    [pypi/warehouse#9536](https://github.com/pypi/warehouse/issues/9536)).
    Callers that drive destructive operations on this result must add a
    sanity check at the call site — see
    {data}`repomatic.lint_changelog.EMPTY_PYPI_SANITY_THRESHOLD` for an
    example.
    ```

    :param package: The PyPI package name.
    :param force_refresh: Ignore any cached response and re-fetch.
    :return: Parsed JSON response, or `None` on any failure.
    """
    if not force_refresh and package in _FETCH_MEMO:
        return _FETCH_MEMO[package]
    result = get_cached_json(
        "pypi",
        package,
        PYPI_API_URL.format(package=package),
        ttl=PYPI_TTL,
        log_label=f"PyPI lookup failed for {package}",
        force_refresh=force_refresh,
    )
    _FETCH_MEMO[package] = result
    return result


_FETCH_MEMO: dict[str, dict[str, Any] | None] = {}
"""In-process snapshots of {func}`_fetch_json` answers, keyed by package.

The disk cache spares the network, not the decode: a mature package's JSON
payload runs to hundreds of kilobytes, and one report renders two or three
accessors per package off the same document. Holding the parsed result for
the process keeps that to one decode. A *force_refresh* bypasses the memo and
replaces the snapshot, so the live re-confirm path stays live; a `None`
failure is memoized too, deliberately, since retrying a dead lookup once per
accessor only multiplies the timeout.
"""


def _project_urls(package: str) -> dict[str, str]:
    """Fetch a package's `project_urls`, keyed by lowercased label.

    Shared by the `project_urls` scanners ({func}`get_source_url` and
    {func}`get_changelog_url`), which each look their keys up in this
    lowercased index of whatever spelling the project wrote: see the note on
    {data}`_SOURCE_URL_KEYS`.

    An unreachable or unknown package yields `{}` rather than `None`, so a
    caller scanning for a key finds nothing and reports it the same way it
    reports a package that simply declares no matching URL.

    :param package: The PyPI package name.
    :return: The declared `project_urls`, keyed by lowercased label.
    """
    data = _fetch_json(package)
    if data is None:
        return {}
    urls: dict[str, str] = data.get("info", {}).get("project_urls") or {}
    return {key.lower(): value for key, value in urls.items()}


class PyPIRelease(NamedTuple):
    """Release metadata for a single version from PyPI."""

    date: str
    """Earliest upload date across all files in `YYYY-MM-DD` format."""

    yanked: bool
    """Whether all files for this version are yanked."""

    package: str
    """PyPI package name this release was fetched from.

    Needed for projects that were renamed: older versions live under a
    former package name and their PyPI URLs must point to that name, not
    the current one.
    """

    yanked_reason: str = ""
    """Why the release was yanked, empty when PyPI records no reason.

    PyPI stores the reason per file and accepts a yank with none at all, so
    this carries the first non-empty one across the version's files.
    """

    uploaded_at: datetime | None = None
    """Earliest upload instant across all files, where {attr}`date` keeps the
    day alone. `None` when PyPI records no upload time."""

    requires_python: str = ""
    """The `requires-python` of the release, empty when it declares none.

    PyPI stores it per file, and the files of a release normally share it, so
    this carries the first one any of them declares.
    """


def pypi_release_dates(
    package: str, *, force_refresh: bool = False
) -> dict[str, PyPIRelease]:
    """Get upload dates, yanked status and `requires-python` for all versions.

    Fetches the package metadata in a single API call. For each version,
    selects the **earliest** upload time across all distribution files as
    the canonical release date. A version is considered yanked only if
    **all** of its files are yanked, and carries the first yank reason any
    of them records, and the first `requires-python` any of them declares.

    :param package: The PyPI package name.
    :param force_refresh: Ignore any cached response and re-fetch.
    :return: Dict mapping version strings to {class}`PyPIRelease` tuples.
        Empty dict if the package is not found or the request fails.
    """
    data = _fetch_json(package, force_refresh=force_refresh)
    if data is None:
        return {}

    result: dict[str, PyPIRelease] = {}
    for version, files in data.get("releases", {}).items():
        if not files:
            continue
        # Select the earliest upload time across all distribution files.
        dates = [f["upload_time"][:10] for f in files if f.get("upload_time")]
        if not dates:
            continue
        earliest_date = min(dates)
        # A version is yanked only if every file is yanked.
        all_yanked = all(f.get("yanked", False) for f in files)
        # The reason is per-file and optional: keep the first non-empty one.
        reason = next(
            (str(f["yanked_reason"]) for f in files if f.get("yanked_reason")),
            "",
        )
        instants = [
            instant
            for f in files
            if (instant := parse_iso_datetime(f.get("upload_time_iso_8601")))
        ]
        requires_python = next(
            (str(f["requires_python"]) for f in files if f.get("requires_python")),
            "",
        )
        result[version] = PyPIRelease(
            date=earliest_date,
            yanked=all_yanked,
            package=package,
            yanked_reason=reason,
            uploaded_at=min(instants, default=None),
            requires_python=requires_python,
        )

    return result


def get_source_url(package: str) -> str | None:
    """Discover the GitHub repository URL for a PyPI package.

    Queries the PyPI JSON API and scans `project_urls` for keys that typically
    point to a source repository on GitHub, then reduces the winner to its
    `https://github.com/owner/repo` root. An entry often points *inside* the
    repository (`/issues`, `/releases`, `/blob/main/changelog.md`), and a
    caller deriving an API slug from it would otherwise ask the releases API
    for `repo/issues`, which answers 404.

    :param package: The PyPI package name.
    :return: The GitHub repository URL, or `None` if not found.
    """
    project_urls = _project_urls(package)
    # The keys known to name the source come first, then every other value.
    candidates = [project_urls.get(key, "") for key in _SOURCE_URL_KEYS]
    candidates.extend(project_urls.values())
    for candidate in candidates:
        parsed = parse_github_repo(candidate)
        if parsed:
            owner, name = parsed
            return f"https://github.com/{owner}/{name}"
    return None


class TrustedPublisher(NamedTuple):
    """OIDC publisher metadata extracted from a PyPI provenance bundle."""

    kind: str
    """Publisher kind, e.g., `"GitHub"` or `"GitLab"`."""

    repository: str
    """Repository slug (`"owner/name"` for GitHub publishers)."""

    workflow: str
    """Workflow filename within `.github/workflows/` (e.g., `"release.yaml"`)."""

    environment: str | None
    """GitHub Actions environment name, when the publisher was scoped to one."""


def get_latest_release_file(package: str) -> tuple[str, str] | None:
    """Return `(version, filename)` for the latest non-yanked release on PyPI.

    Picks the version with the most recent earliest-upload time and returns
    a representative distribution file from that version. Wheels are
    preferred over sdists since wheels are guaranteed to exist for any
    package built with modern tooling.

    Two releases uploaded on the same day are ordered by PEP 440, not by the
    version string: a raw string comparison sorts `1.9.0` above `1.10.0` and
    would return the older of the two as the latest. Versions PEP 440 cannot
    parse are skipped, since nothing can rank them.

    :param package: The PyPI package name.
    :return: Tuple of `(version, filename)`, or `None` if the package
        has no published releases or the request fails.
    """
    data = _fetch_json(package)
    if data is None:
        return None

    releases: dict[str, list[dict]] = data.get("releases") or {}
    candidates: list[tuple[str, Version, str, str]] = []
    for version, files in releases.items():
        live_files = [f for f in files if not f.get("yanked", False)]
        if not live_files:
            continue
        upload_dates = [f["upload_time"] for f in live_files if f.get("upload_time")]
        if not upload_dates:
            continue
        parsed = safe_version(version)
        if parsed is None:
            continue
        wheels = [f for f in live_files if f.get("filename", "").endswith(".whl")]
        chosen = wheels[0] if wheels else live_files[0]
        candidates.append((min(upload_dates), parsed, version, chosen["filename"]))

    if not candidates:
        return None
    _date, _parsed, version, filename = max(candidates)
    return version, filename


def _parse_publishers(data: dict[str, Any]) -> list[TrustedPublisher]:
    """The publishers named by the bundles of a provenance object.

    Bundles and fields of an unexpected shape are skipped, not raised on.
    """
    raw_bundles = data.get("attestation_bundles")
    bundles = raw_bundles if isinstance(raw_bundles, list) else []
    publishers: list[TrustedPublisher] = []
    for bundle in bundles:
        if not isinstance(bundle, dict):
            continue
        publisher = bundle.get("publisher")
        if not isinstance(publisher, dict):
            continue
        kind = publisher.get("kind")
        repository = publisher.get("repository")
        workflow = publisher.get("workflow")
        if not (
            isinstance(kind, str)
            and isinstance(repository, str)
            and isinstance(workflow, str)
        ):
            continue
        environment = publisher.get("environment")
        if environment is not None and not isinstance(environment, str):
            environment = None
        publishers.append(
            TrustedPublisher(
                kind=kind,
                repository=repository,
                workflow=workflow,
                environment=environment,
            )
        )
    return publishers


def get_trusted_publishers(
    package: str, version: str, filename: str
) -> list[TrustedPublisher] | None:
    """Fetch PEP 740 provenance for a file and extract publisher entries.

    Calls {data}`PYPI_PROVENANCE_URL` and parses the `attestation_bundles`
    array. Each bundle's `publisher` object names the OIDC identity that
    uploaded the file.

    :param package: The PyPI package name.
    :param version: The release version (e.g., `"1.2.3"`).
    :param filename: The distribution filename (e.g.,
        `"my_pkg-1.2.3-py3-none-any.whl"`).
    :return: List of {class}`TrustedPublisher` entries (possibly empty when
        provenance exists but no bundles are present), or `None` when the
        endpoint returns 404 or any network/parse error occurs (signal that
        no provenance is available rather than that none was registered).
    """
    url = PYPI_PROVENANCE_URL.format(
        package=package, version=version, filename=filename
    )
    data = get_json_soft(url, f"PyPI provenance lookup failed for {package} {version}")
    if not isinstance(data, dict):
        return None

    return _parse_publishers(data)


@dataclass(frozen=True)
class ReleaseProvenance:
    """What PyPI records about how the files of one release were published.

    A file uploaded through trusted publishing carries PEP 740 provenance:
    attestations, signed through Sigstore, naming the repository and the
    workflow that uploaded it. A file uploaded with an API token, by hand or by
    a token thief, carries none, even beside attested files of the same release.
    """

    known: bool
    """Whether PyPI answered. `False` when a lookup failed: the release may or
    may not carry provenance."""

    files: int = 0
    """Number of files in the release."""

    attested_files: int = 0
    """Number of those files that carry provenance."""

    publisher: str = ""
    """Repository of the trusted publisher, like `pypa/packaging`. Empty when no
    file carries provenance, or when its provenance names no publisher."""

    workflow: str = ""
    """Workflow filename of the trusted publisher, like `release.yaml`. Empty
    when {attr}`publisher` is."""

    @property
    def attested(self) -> bool:
        """Whether at least one file of the release carries provenance."""
        return self.attested_files > 0

    @property
    def fully_attested(self) -> bool:
        """Whether every file of the release carries provenance.

        PyPI's Security tab warns about the other attested case, a release
        with some files that carry none, as "Incomplete Provenance".
        """
        return self.attested and self.attested_files == self.files


def file_provenance(package: str) -> dict[str, str | None]:
    """Read which files of *package* carry PEP 740 provenance.

    One read of the Simple API answers for every file of every release, so a
    caller that looks up several releases of a package reads it once, and
    hands it to each {func}`release_provenance` call.

    :param package: The PyPI package name.
    :return: Each file name to its {data}`PYPI_PROVENANCE_URL`, or to `None`
        for a file uploaded without provenance. Empty when PyPI could not be
        read.
    """
    index = get_json_soft(
        PYPI_SIMPLE_URL.format(package=package),
        f"PyPI index lookup failed for {package}",
        headers={"Accept": PYPI_SIMPLE_JSON},
    )
    return {
        file["filename"]: file["provenance"]
        for file in (index.get("files") or [] if isinstance(index, dict) else [])
        if isinstance(file, dict) and file.get("filename") and "provenance" in file
    }


def release_provenance(
    package: str,
    version: str,
    *,
    provenance_urls: Mapping[str, str | None] | None = None,
) -> ReleaseProvenance:
    """Look up the PEP 740 provenance of every file of one release of *package*.

    Every file counts: a token thief can add a file to a release that trusted
    publishing uploaded, and the files already there keep their provenance.
    The JSON API lists the files of the release, and the Simple API says which
    of them carry provenance. The publisher comes from one attested file,
    preferring a wheel.

    A failed lookup, or a Simple API page that misses a file of the release,
    gives an unknown provenance, which a caller must not read as an absence. A
    failed publisher lookup leaves the publisher empty and keeps the counts.

    :param package: The PyPI package name.
    :param version: The release version.
    :param provenance_urls: The {func}`file_provenance` of *package*, when the
        caller already read it. Read here otherwise.
    :return: The provenance, or an unknown one when PyPI could not be read.
    """
    data = get_json_soft(
        PYPI_VERSION_API_URL.format(package=package, version=version),
        f"PyPI release lookup failed for {package} {version}",
    )
    filenames = [
        file["filename"]
        for file in (data.get("urls") or [] if isinstance(data, dict) else [])
        if isinstance(file, dict) and file.get("filename")
    ]
    if not filenames:
        return ReleaseProvenance(known=False)
    if provenance_urls is None:
        provenance_urls = file_provenance(package)
    if any(filename not in provenance_urls for filename in filenames):
        return ReleaseProvenance(known=False)
    attested = [filename for filename in filenames if provenance_urls[filename]]
    if not attested:
        return ReleaseProvenance(known=True, files=len(filenames))
    wheels = [filename for filename in attested if filename.endswith(".whl")]
    publishers = get_trusted_publishers(package, version, (wheels or attested)[0])
    publisher = publishers[0] if publishers else None
    return ReleaseProvenance(
        known=True,
        files=len(filenames),
        attested_files=len(attested),
        publisher=publisher.repository if publisher else "",
        workflow=publisher.workflow if publisher else "",
    )


def release_wheel(package: str, version: str) -> tuple[str, str] | None:
    """Locate the wheel of one release of *package* on PyPI.

    :param package: The PyPI package name.
    :param version: The release version.
    :return: The download URL of the first wheel the release lists, and the
        SHA-256 hex digest PyPI records for it. `None` when PyPI could not be
        read, or lists no wheel with both.
    """
    data = get_json_soft(
        PYPI_VERSION_API_URL.format(package=package, version=version),
        f"PyPI release lookup failed for {package} {version}",
    )
    files = data.get("urls") if isinstance(data, dict) else None
    for file in files if isinstance(files, list) else []:
        if not isinstance(file, dict):
            continue
        url = file.get("url")
        digests = file.get("digests")
        sha256 = digests.get("sha256") if isinstance(digests, dict) else None
        if (
            str(file.get("filename", "")).endswith(".whl")
            and isinstance(url, str)
            and isinstance(sha256, str)
        ):
            return url, sha256
    return None


def get_changelog_url(package: str) -> str | None:
    """Discover the changelog URL for a PyPI package.

    Queries the PyPI JSON API and scans `project_urls` for keys that
    typically point to a changelog or release notes page. Keys are matched
    case-insensitively, for the reason spelled out on
    `_SOURCE_URL_KEYS`: PyPI preserves whatever spelling the project
    wrote, so `Changelog`, `changelog` and `CHANGELOG` all occur in the wild.

    :param package: The PyPI package name.
    :return: The changelog URL, or `None` if not found.
    """
    project_urls = _project_urls(package)
    for key in _CHANGELOG_URL_KEYS:
        candidate = project_urls.get(key, "")
        if candidate:
            return candidate.rstrip("/")
    return None


def sdist_name_version(dist_dir: Path) -> tuple[str, str]:
    """Read the project name and version off the sdist in *dist_dir*.

    An sdist is named `{name}-{version}.tar.gz`, with a name normalized to hold
    no hyphen, so the last hyphen of the stem splits the two.

    :param dist_dir: Directory holding the distributions of one release.
    :return: The normalized project name and the version.
    :raises ValueError: When *dist_dir* holds no sdist, or one whose name
        does not split.
    """
    sdists = sorted(dist_dir.glob(f"*{SDIST_SUFFIX}"))
    if not sdists:
        msg = f"{dist_dir} holds no sdist to read the release from."
        raise ValueError(msg)
    stem = sdists[0].name.removesuffix(SDIST_SUFFIX)
    name, _, version = stem.rpartition("-")
    if not name or not version:
        msg = f"Cannot read a project name and a version off {sdists[0].name}."
        raise ValueError(msg)
    return name, version


def wait_for_release(
    package: str,
    version: str,
    *,
    attempts: int = PROPAGATION_ATTEMPTS,
    delay: float = PROPAGATION_DELAY,
) -> int | None:
    """Poll PyPI until *version* of *package* answers on its JSON API.

    `uv publish` returns once PyPI accepts the upload, but its index and CDN
    can take minutes to serve the release everywhere. Automation that reacts
    to the release at once (a downstream repository bumping its pin, or this
    project syncing its own workflow references against itself) would race
    that window and fail to resolve the version. The release lane waits here
    instead, so nothing after it inherits the race.

    Each lookup reads the API afresh: the cached reads of this module would
    serve the snapshot taken before the upload.

    :param package: The PyPI package name.
    :param version: The version just published.
    :param attempts: Lookups to make before giving up.
    :param delay: Seconds to wait between two lookups.
    :return: The number of the lookup that found the version, or `None` when
        none did.
    """
    url = PYPI_VERSION_API_URL.format(package=package, version=version)
    for attempt in range(1, attempts + 1):
        found = get_json_soft(url, f"PyPI does not serve {package} {version} yet")
        if found is not None:
            return attempt
        if attempt < attempts:
            sleep(delay)
    return None
