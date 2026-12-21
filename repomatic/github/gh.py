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

"""Generic wrapper for the `gh` CLI.

```{note}

Workflow steps must set `GH_TOKEN` explicitly: `GITHUB_TOKEN` is a
secret expression in GitHub Actions, not an automatic environment variable.
The standard pattern is `GH_TOKEN: ${{ secrets.REPOMATIC_PAT || github.token }}`
for steps that prefer a PAT, or `GH_TOKEN: ${{ github.token }}` otherwise.

As defense-in-depth, {func}`run_gh_command` promotes `REPOMATIC_PAT` to
`GH_TOKEN` when set, and promotes `GITHUB_TOKEN` to `GH_TOKEN` when
`GH_TOKEN` is absent.  A `Requires authentication` 401 (a GitHub-side
auth incident or a fine-grained PAT scope quirk) is first retried with
the **same** token after a short back-off, catching transient flaps that
clear on their own.  A `Bad credentials` 401 skips that wait: an expired
or revoked PAT never recovers on a retry.  Either then falls back to
`GITHUB_TOKEN` if available and different.  When every retry path is
exhausted, the raised {class}`GhCommandError` is annotated with the current
[githubstatus.com](https://www.githubstatus.com) summary so operators
are not sent chasing PAT scopes during an upstream incident.
```
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from subprocess import TimeoutExpired, run
from time import sleep, time

from ..tooling.binaries import ensure_binary
from ..tooling.registry import BinaryInstallError
from .status import with_status_annotation

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Generator, Iterator, Mapping, Sequence
    from subprocess import CompletedProcess
    from typing import Any

_HTTP_STATUS_RE = re.compile(r"(?:HTTP|non-200 OK status code:) (\d{3})")
"""The HTTP status `gh` writes into its error output.

`gh api` and the REST calls write it as `HTTP 404`. A GraphQL call of another
command, like `gh pr edit`, writes `non-200 OK status code: 504` instead."""

_RATE_LIMIT_MARKER = "rate limit"
"""What the message of a `403` holds when GitHub refused it for a spent quota.

GitHub answers a request past either of its rate limits with a `403` or a `429`.
A `403` also means a missing permission, which no wait cures, so the message
tells the two apart: it opens on `API rate limit exceeded` for the primary
limit, and names a `secondary rate limit` for the other one. Matched without
regard to case."""

_AUTH_FALLBACK_MARKERS = ("Bad credentials", "Requires authentication")
"""Stderr substrings that mean: the primary token's auth context was
rejected. Both surface as a 401 from the GitHub API. `Bad credentials`
covers expired or revoked tokens; `Requires authentication` covers
GitHub-side auth incidents and fine-grained PAT scope mismatches that
GitHub treats as "no auth present" for that resource. In both cases the
ambient `GITHUB_TOKEN` is a meaningful fallback because it is a
different credential issued by Actions itself."""

_TRANSIENT_AUTH_MARKERS = ("Requires authentication",)
"""Subset of {data}`_AUTH_FALLBACK_MARKERS` worth retrying with the *same*
token. `Bad credentials` is excluded: it means the PAT is expired or revoked,
which no wait reverses. A retry on it only delays the cross-token fallback and
buries the cause under retry warnings. Both markers still reach the cross-token
fallback, where a second credential can recover either."""

_TRANSIENT_AUTH_BACKOFF_SECONDS = (1, 3)
"""Sleep durations between bounded same-token retries on a 401. Empty tuple
disables the retry loop. A `Requires authentication` 401 can come back on one
call and clear on the next with the *same* token, so a short retry absorbs it
before the cross-token fallback or the final raise. Two retries (1s + 3s) cover
the common auth-flap window without hiding a real credential problem behind
seconds of idle wait."""

_TRANSIENT_THROTTLE_MARKERS = (
    "No server is currently available to service your request",
)
"""GitHub's secondary rate limit, as answered to a burst of API calls.

Unlike the primary limit, which counts requests per hour, this one fires on
the shape of the traffic: too many calls in too short a window. A
`sample-metrics` forward pass reads a hundred-odd repositories back to back,
and the star reconstruction pages through each one's star history thirty
weeks at a time; either burst can trip it, which then refuses every remaining
call of the run alike. The refusal lifts on its own within the minute, so the
same-token retry spends its schedule sleeping rather than failing the tail of
the run."""

_TRANSIENT_STREAM_MARKERS = ("; CANCEL; received from peer",)
"""An HTTP/2 stream the server end cancelled, as `gh` reports it.

`gh` prints `stream error: stream ID 5; CANCEL; received from peer` when the
other end drops one request of its connection. The error names no HTTP status,
but it comes from a call that reached the server, which a `gh` that cannot
start never does, and the next call opens a new stream. The other reset codes
stay final: a query string holding a raw emoji gets `PROTOCOL_ERROR` from GitHub
on every attempt."""

_TRANSIENT_CONNECTION_MARKERS = (
    "connection reset by peer",
    "net/http: TLS handshake timeout",
    "network is down",
    "connect: network is unreachable",
    "connect: no route to host",
    "i/o timeout",
    "operation timed out",
    "connection timed out",
    "unexpected EOF",
    "Bad Gateway",
    "error connecting to",
)
"""A connection that failed on its way to the host, as `gh` reports it.

`gh` prints `net/http: TLS handshake timeout` when the server, or a proxy on the
way to it, accepts the connection but does not finish the handshake in time. It
prints `read: connection reset by peer` when one of them drops an open
connection, and `connect: network is down` when the network of the machine drops,
like a phone hotspot that loses its signal. A network that loses its route prints
`connect: network is unreachable` or `connect: no route to host`, and one that
stops answering prints `i/o timeout`. A read that gets no answer prints
`read: operation timed out` on macOS and `read: connection timed out` on Linux,
and a connection closed in the middle of an answer prints `unexpected EOF`. A
proxy that cannot reach the host answers its `CONNECT` with a `502`, which `gh`
prints as a bare `Bad Gateway`, with no `HTTP` before it. A host name that does
not resolve, like when the network drops before its DNS answers, makes `gh`
print `error connecting to api.github.com`, then
`check your internet connection or https://githubstatus.com`. These errors name
no HTTP status, but a `gh` that cannot start never prints them, and the next
call opens a new connection. The other network errors stay final, like a host
that refuses the connection."""

_TRANSIENT_SERVER_MARKERS = ("Something went wrong while executing your query",)
"""GitHub's GraphQL answer to a query that failed on the server side.

`gh` prints `GraphQL: Something went wrong while executing your query`, with no
HTTP status, when the API failed internally or timed out. The rest of the message
gives the time of the query, and an ID to include when reporting the issue. The
same query can succeed when it is sent again. A mutation can also have run before
the failure, so only an idempotent command retries it: see the *idempotent*
parameter of {func}`run_gh_command`."""

_TRANSIENT_THROTTLE_BACKOFF_SECONDS = (15, 30, 60)
"""Sleep durations between bounded same-token retries on a secondary limit.

Sized to the refusal's own timescale: it clears within the minute, so the
first wait already lands past most of them, and the schedule's whole budget
of 105 seconds stays cheaper than the re-run a failed sampling pass costs.
Unlike the auth schedule this one never feeds the cross-token fallback: a
throttled token is not a wrong one, and swapping credentials against an
abuse-detection refusal would only spread the burst across two identities."""

_TRANSIENT_SERVER_BACKOFF_SECONDS = (5, 15)
"""Sleep durations between bounded same-token retries on a server error.

A server error is a `5xx` status or a GraphQL server error. The schedule is
shorter than the throttle one: a server error names no window to wait out. Only
an idempotent command uses this schedule. An empty tuple disables it."""

_PR_REFUSAL_MARKER = (
    "GitHub Actions is not permitted to create or approve pull requests"
)
"""GitHub's refusal of a pull request that `GITHUB_TOKEN` opens or approves.

`gh pr create` prints it after `pull request create failed: GraphQL:` while the
repository setting **Allow GitHub Actions to create and approve pull requests**
is off. A repository of a personal account has it off by default, and an
organization repository inherits it from the organization. In the bundled
workflows, only a job without `REPOMATIC_PAT` gets it: each step that opens a
pull request passes `secrets.REPOMATIC_PAT || github.token`. The raised error
then carries `_PR_REFUSAL_HINT` too.

No `lint-repo` check reads the setting. The endpoint that returns it,
`GET /repos/{owner}/{repo}/actions/permissions/workflow`, needs the
Administration permission, and no `permissions:` key grants that permission to
`GITHUB_TOKEN`. A PAT that holds it opens the pull requests itself, and the
setting does not apply to a PAT.
"""

_PR_REFUSAL_HINT = (
    "The repository does not let `GITHUB_TOKEN` open or approve a pull request."
    " Set the `REPOMATIC_PAT` secret, or turn on Settings → Actions → General →"
    " Workflow permissions → Allow GitHub Actions to create and approve pull"
    " requests. See https://repomatic.net/security#permissions-and-token"
)
"""What to do about `_PR_REFUSAL_MARKER`, written under the error."""

_CALL_TIMEOUT_SECONDS = 300
"""Seconds one `gh` call may run before it is stopped.

A `gh` call whose connection stalls can block for hours, and the command that
made it blocks with it: a `ci-status --wait` watch, or a CI job until its
`timeout-minutes`. An API read takes seconds, so five minutes still lets a slow
one finish. The stopped call fails with a transient {class}`GhCommandError`, and
`ci-status --wait` then polls again."""

_TRANSFER_TIMEOUT_SECONDS = 1800
"""Seconds a `gh` call that moves release assets may run before it is stopped.

Its duration grows with the size of the assets. Thirty minutes moves the 218 MiB
of the `8.3.0` assets at 124 KiB/s."""


class GhCommandError(RuntimeError):
    """A `gh` command that still failed after every retry.

    The message is the command's error output. It adds what to do when GitHub
    refuses a pull request from `GITHUB_TOKEN`, or else the
    [githubstatus.com](https://www.githubstatus.com) annotation when an incident
    is active. The attributes keep what a caller branches on, so no caller has
    to search the message for an HTTP status.
    """

    def __init__(
        self,
        message: str,
        *,
        stdout: str = "",
        stderr: str | None = None,
        timed_out: bool = False,
    ) -> None:
        super().__init__(message)
        self.stdout = stdout
        """What the command wrote to its standard output before it failed.

        `gh api graphql` writes the partial `data` here when a query fails
        only in part, see {func}`gh_graphql`.
        """
        self.stderr = message if stderr is None else stderr
        """The command's standard error, without the status annotation.

        Defaults to *message*, which is the error output when no annotation
        was added to it.
        """
        self.status: int | None = _http_status(self.stderr)
        """The HTTP status of the failed API call.

        `None` when the error output names none: a network error, a `gh`
        usage error.
        """
        self.timed_out = timed_out
        """Whether the command ran past its timeout, and was stopped."""

    @property
    def rate_limited(self) -> bool:
        """Whether GitHub refused the call for a spent quota.

        GitHub refuses a spent quota with a `429`, or with a `403` whose message
        names the limit, and `gh api graphql` reports its secondary limit with no
        HTTP status (see `_TRANSIENT_THROTTLE_MARKERS`). The refusal lifts on its
        own, but it covers every call alike until then: see
        {func}`rate_limit_wait` for how long it lasts.
        """
        if self.status is None:
            return bool(_matched_marker(self.stderr, _TRANSIENT_THROTTLE_MARKERS))
        if self.status == 429:
            return True
        return self.status == 403 and _RATE_LIMIT_MARKER in self.stderr.casefold()

    @property
    def transient(self) -> bool:
        """Whether the same command may succeed when run again later.

        True for a server error (`5xx`), for a rate limit (see
        {attr}`rate_limited`), and for a command stopped at its timeout, since the
        next call opens a new connection. An HTTP/2 stream the server cancelled
        has no HTTP status, and is transient too (see `_TRANSIENT_STREAM_MARKERS`),
        like a connection that a TLS timeout, a reset, a network drop or a failed
        DNS lookup cut (see `_TRANSIENT_CONNECTION_MARKERS`) and a GraphQL query
        that failed on the server side (see `_TRANSIENT_SERVER_MARKERS`). Any
        other client error (`4xx`) is not transient: the same request gets the
        same answer. Nor is any other failure with no HTTP status: a network
        error then reads the same as a `gh` that cannot start.
        """
        if self.timed_out or self.rate_limited:
            return True
        if self.status is None:
            return bool(
                _matched_marker(self.stderr, _TRANSIENT_STREAM_MARKERS)
                or _matched_marker(self.stderr, _TRANSIENT_CONNECTION_MARKERS)
                or _matched_marker(self.stderr, _TRANSIENT_SERVER_MARKERS)
            )
        return self.status >= 500


class GhOutputError(RuntimeError):
    """A `gh` command that ran, but printed something other than the JSON asked for.

    Kept apart from {class}`GhCommandError`: a caller may treat a command that
    could not run as fatal and an unreadable answer as a soft miss.
    """


def _http_status(stderr: str) -> int | None:
    """The HTTP status *stderr* names, or `None` if it names none."""
    match = _HTTP_STATUS_RE.search(stderr)
    return int(match[1]) if match else None


def _matched_marker(stderr: str, markers: tuple[str, ...]) -> str | None:
    """Return the first *markers* entry present in *stderr*.

    Returns `None` when none match. Centralizes the marker scan while
    keeping each caller explicit about which set it acts on: the
    transient-retry loop and the cross-token fallback deliberately differ,
    so a shared default would hide the distinction.

    :param stderr: The failed command's standard error.
    :param markers: One of the marker families of this module.
    :return: The matched marker, or `None`.
    """
    return next((m for m in markers if m in stderr), None)


@cache
def gh_executable() -> str:
    """Resolve the `gh` binary every call in this package shells out to.

    Prefers the registry-pinned build over whatever `$PATH` offers, which is
    the rule for any tool repomatic shells out to: the registry pin carries a
    version, a checksum and a cooldown, while `$PATH` carries none of the three
    and hands each runner image (and each developer laptop) a different `gh`.

    ```{caution}
    Falls back to bare `gh` on `$PATH` when the registry build cannot be
    obtained. Unlike a formatter, `gh` is on the critical path of jobs that
    have already done real work (a release publish, an issue upsert), so a
    download failure must not strand them: a hosted runner ships a usable
    `gh`, and degrading to it beats failing the job. The fallback is logged,
    never silent. A container job, like the `manylinux` build of a binary,
    ships no `gh` at all: {func}`run_gh_command` then raises
    {class}`GhCommandError`, which a housekeeping caller like `prune-caches`
    reports as a warning.
    ```

    Memoized: the install-and-verify path runs once per process however many
    of the ~60 call sites fire.
    """
    try:
        return str(ensure_binary("gh", token=resolve_gh_token()))
    except (BinaryInstallError, OSError) as error:
        logging.warning(
            "Could not install the pinned gh, falling back to whatever is on PATH "
            f"(unpinned and unverified): {error}"
        )
        return "gh"


def resolve_gh_token() -> str:
    """Return the GitHub token from environment variables.

    The canonical lookup order for every GitHub API access in the package:
    `REPOMATIC_PAT` > `GH_TOKEN` > `GITHUB_TOKEN`. Empty string when no
    variable is set.
    """
    return (
        os.environ.get("REPOMATIC_PAT")
        or os.environ.get("GH_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
        or ""
    )


def api_headers() -> dict[str, str]:
    """Build GitHub API request headers, authenticated when a token is present.

    The one place a direct HTTP call to the GitHub API gets its headers, so
    every such call agrees on the `Accept` media type and the authentication
    scheme. `Bearer` is the scheme GitHub documents, and it carries both
    classic and fine-grained tokens.

    A token raises the rate limit from 60 to at least 1,000 requests/hour,
    which matters when iterating every tool and action in CI. Resolution
    follows the canonical {func}`resolve_gh_token` order, so a repo carrying
    only `REPOMATIC_PAT` gets authenticated reads here too, not just through
    the `gh` CLI.

    :return: Request headers, with `Authorization` present only when a token
        is set.
    """
    headers = {"Accept": "application/vnd.github+json"}
    token = resolve_gh_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def gh_env(token: str | None = None) -> dict[str, str] | None:
    """Child environment promoting a token to `GH_TOKEN`, or `None` for none.

    The one spelling of the promotion every `gh`-reading subprocess gets
    (`gh` itself, and `labelmaker`, which reads the same variable): the
    canonical {func}`resolve_gh_token` winner is injected as `GH_TOKEN`, a
    value-preserving no-op when `GH_TOKEN` itself won the resolution.

    :param token: The credential to promote; resolved when omitted. An empty
        resolution returns `None`, leaving the child the parent environment.
    """
    if token is None:
        token = resolve_gh_token()
    return {**os.environ, "GH_TOKEN": token} if token else None


def _run_gh(
    cmd: list[str], env: dict[str, str] | None, timeout: float
) -> CompletedProcess[str]:
    """Run one `gh` command line, capturing its output.

    :param timeout: Seconds after which the command is stopped.
    :raises GhCommandError: The binary could not start, as in a container job
        that ships no `gh` once the pinned build failed to download, or the
        command ran past *timeout*.
    """
    try:
        return run(
            cmd,
            capture_output=True,
            encoding="UTF-8",
            check=False,
            env=env,
            timeout=timeout,
        )
    except TimeoutExpired as error:
        msg = f"`gh {' '.join(cmd[1:3])}` did not finish in {timeout:g} seconds."
        raise GhCommandError(msg, timed_out=True) from error
    except OSError as error:
        msg = f"Cannot run {cmd[0]}: {error}"
        raise GhCommandError(msg) from error


def run_gh_command(
    args: list[str], *, transfer: bool = False, idempotent: bool = False
) -> str:
    """Run a `gh` CLI command and return stdout.

    Token priority: `REPOMATIC_PAT` > `GH_TOKEN` > `GITHUB_TOKEN`.
    The `gh` CLI does not recognize `REPOMATIC_PAT`, so when set it is
    injected as `GH_TOKEN`.  A `Requires authentication` 401 from the
    primary token is first retried with the **same** token after a short
    bounded back-off (see `_TRANSIENT_AUTH_BACKOFF_SECONDS`), absorbing
    transient GitHub auth flaps that resolve on their own; a `Bad
    credentials` 401 skips straight past it, since a revoked or expired
    token cannot clear on a retry. A secondary rate-limit refusal gets the
    same treatment on its own, longer schedule (see
    `_TRANSIENT_THROTTLE_BACKOFF_SECONDS`), since it lifts on its own
    within the minute. A server error, which is a `5xx` status or a GraphQL
    server error, is retried on a third schedule (see
    `_TRANSIENT_SERVER_BACKOFF_SECONDS`), for an *idempotent* command only.
    If 401s persist, the command is
    then retried with `GITHUB_TOKEN` if available and different, letting
    CI jobs degrade gracefully to the standard Actions token instead of
    failing outright on a stale PAT.  When every retry path is exhausted,
    the raised {class}`GhCommandError` carries a
    [githubstatus.com](https://www.githubstatus.com) annotation when an
    incident is active. When GitHub refuses a pull request from
    `GITHUB_TOKEN`, the error names the two ways to lift the refusal instead.

    Each attempt is stopped after `_CALL_TIMEOUT_SECONDS`, or
    `_TRANSFER_TIMEOUT_SECONDS` for a *transfer*. A stopped attempt raises a
    transient {class}`GhCommandError` at once, without the retries above.

    :param args: Command arguments to pass to `gh`.
    :param transfer: The command moves release assets, so its duration grows
        with their size.
    :param idempotent: The command has the same effect when it runs twice, like
        `gh pr edit`. Only such a command retries a server error, since the
        failed attempt may have changed something before it failed.
    :return: The stdout output from the command.
    :raises GhCommandError: If the command fails (after retries and fallback,
        if attempted).
    """
    cmd = [gh_executable(), *args]
    logging.debug(f"Running: {' '.join(cmd)}")

    github_token = os.environ.get("GITHUB_TOKEN")
    primary = resolve_gh_token()
    env = gh_env(primary)
    timeout = _TRANSFER_TIMEOUT_SECONDS if transfer else _CALL_TIMEOUT_SECONDS
    process = _run_gh(cmd, env, timeout)

    # Bounded same-token retry, before the cross-token fallback. Catches
    # transient GitHub failures a re-run with the same credential clears:
    # auth flaps, within seconds, secondary rate limits, within the minute,
    # and, for an idempotent command, server errors, each paying its own
    # schedule. Scoped to those failures: anything else must not pay the wait.
    auth_delays = iter(_TRANSIENT_AUTH_BACKOFF_SECONDS)
    throttle_delays = iter(_TRANSIENT_THROTTLE_BACKOFF_SECONDS)
    server_delays = iter(_TRANSIENT_SERVER_BACKOFF_SECONDS if idempotent else ())
    while process.returncode:
        if marker := _matched_marker(process.stderr, _TRANSIENT_AUTH_MARKERS):
            delay = next(auth_delays, None)
            failure = f"returned 401 ({marker})"
        elif marker := _matched_marker(process.stderr, _TRANSIENT_THROTTLE_MARKERS):
            delay = next(throttle_delays, None)
            failure = f"hit a secondary rate limit ({marker})"
        elif marker := _matched_marker(process.stderr, _TRANSIENT_SERVER_MARKERS):
            delay = next(server_delays, None)
            failure = f"hit a GraphQL server error ({marker})"
        elif (status := _http_status(process.stderr)) and status >= 500:
            delay = next(server_delays, None)
            failure = f"returned {status}"
        else:
            break
        if delay is None:
            break
        logging.warning(
            f"gh command {failure}, retrying in {delay}s with the same token."
        )
        sleep(delay)
        process = _run_gh(cmd, env, timeout)

    if process.returncode:
        stderr = process.stderr
        # On a 401 from the primary token, fall back to GITHUB_TOKEN if
        # available and different.  Both "Bad credentials" (expired PAT)
        # and "Requires authentication" (GitHub auth incident, scope quirk)
        # are recoverable when a second credential is on hand.
        auth_marker = _matched_marker(stderr, _AUTH_FALLBACK_MARKERS)
        if auth_marker and github_token and github_token != primary:
            logging.warning(
                f"Primary token returned 401 ({auth_marker}), retrying with "
                "GITHUB_TOKEN."
            )
            retry = _run_gh(cmd, gh_env(github_token), timeout)
            if not retry.returncode:
                return retry.stdout
            logging.warning("GITHUB_TOKEN fallback also failed.")

        logging.debug(f"gh command failed: {stderr}")
        if _PR_REFUSAL_MARKER in stderr:
            # A repository setting refuses the call: an incident note would
            # point at the wrong cause.
            message = f"{stderr.rstrip()}\n{_PR_REFUSAL_HINT}\n"
        else:
            message = with_status_annotation(stderr, sep="\n")
        raise GhCommandError(message, stdout=process.stdout, stderr=stderr)

    return process.stdout


@contextmanager
def temp_body_file(body: str) -> Generator[Path, None, None]:
    """Materialize a rendered body as a temporary file, then remove it.

    Every write path hands its body to `gh` as a file: `--body-file` for an
    issue or a pull request, `--notes-file` for a release. An inline body is one
    argument, which Linux caps at 128 KiB: see
    {data}`repomatic.github.outputs.MAX_STEP_OUTPUT_BYTES`. Owning the temp
    file at this layer keeps callers working in the currency they actually
    produce (rendered markdown) instead of each repeating the same write /
    `try` / `unlink` envelope.
    """
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".md",
        delete=False,
        encoding="UTF-8",
    ) as handle:
        handle.write(body)
        path = Path(handle.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def parse_create_output(output: str, kind: str) -> tuple[int, str]:
    """Read the number and URL of a thread out of `gh {kind} create` output.

    `gh issue create` and `gh pr create` both print the new thread's URL last,
    in the form `https://github.com/owner/repo/{issues,pull}/123`. Read the
    last line rather than the whole output: `gh` prepends advisory lines of
    its own (a deprecation notice, a "Warning: N uncommitted changes" banner),
    and parsing the joined output turns one of those into an error that reads
    as a failed creation when the thread was in fact created.

    :param output: The raw `gh ... create` standard output.
    :param kind: The thread kind for the error message, `issue` or `pr`.
    :return: The `(number, url)` pair of the created thread.
    :raises RuntimeError: When the output carries no parsable thread URL.
    """
    lines = [line.strip() for line in output.strip().splitlines() if line.strip()]
    url = lines[-1].rstrip("/") if lines else ""
    tail = url.rsplit("/", 1)[-1]
    if not tail.isdigit():
        msg = f"Could not read a thread number from `gh {kind} create`: {output!r}"
        raise RuntimeError(msg)
    return int(tail), url


def gh_json(
    args: Sequence[str], *, soft: bool = False, idempotent: bool = True
) -> Any | None:
    """Run a `gh` command that prints JSON, and return the parsed value.

    The one entry point for every `gh` call whose output is JSON: an API read
    (`gh api`) as well as a JSON listing (`gh release view --json`).

    :param args: Command arguments to pass to `gh`.
    :param soft: Return `None` when the command fails or prints something that
        is not JSON, and log the cause at debug level. A caller sets it when a
        failed read only means "nothing to report", as a lint probe does.
    :param idempotent: Retry a server error, see {func}`run_gh_command`. A read
        is safe to send twice, so this is the default. A command that changes
        something passes `False`.
    :return: The parsed JSON value, or `None` on a failure when *soft* is set.
    :raises GhCommandError: When the command fails and *soft* is not set.
    :raises GhOutputError: When the output is not JSON and *soft* is not set.
    """
    try:
        output = run_gh_command(list(args), idempotent=idempotent)
    except RuntimeError as error:
        if not soft:
            raise
        logging.debug(f"gh {' '.join(args)} failed: {error}")
        return None
    try:
        return json.loads(output)
    except json.JSONDecodeError as error:
        msg = f"gh {' '.join(args)} returned unparsable JSON: {error}"
        if not soft:
            raise GhOutputError(msg) from error
        logging.debug(msg)
        return None


def rate_limit_wait() -> float | None:
    """Seconds until GitHub restores the spent quota of the `gh` token.

    Reads `GET /rate_limit`, which spends no quota. Each resource with no request
    left names the time its quota resets, and the latest of them is the one to
    wait for. GitHub's secondary rate limit is in none of them: it names no reset
    time.

    :return: The seconds left, `0` when the reset time already passed. `None`
        when no resource is spent, or when the read fails.
    """
    payload = gh_json(["api", "rate_limit"], soft=True)
    resources = payload.get("resources") if isinstance(payload, dict) else None
    if not isinstance(resources, dict):
        return None
    resets = [
        float(limit["reset"])
        for limit in resources.values()
        if isinstance(limit, dict)
        and limit.get("remaining") == 0
        and isinstance(limit.get("reset"), (int, float))
    ]
    if not resets:
        return None
    return max(max(resets) - time(), 0.0)


def gh_api_pages(endpoint: str, *, key: str = "") -> list[Any]:
    """Read every page of a paginated REST endpoint, and return their items.

    `gh api --paginate --slurp` follows the `Link` headers and wraps every page
    in one JSON array, so the pages parse at once rather than line by line.

    :param endpoint: The REST endpoint, query string included. Send `per_page`
        in it to keep the page count low.
    :param key: The field holding the items, for an endpoint that wraps them in
        an object, like `workflow_runs` for the runs endpoints. Empty for an
        endpoint that answers with an array.
    :return: The items of every page, in API order.
    :raises GhCommandError: When the command fails.
    :raises GhOutputError: When the output is not JSON.
    """
    pages = gh_json(["api", "--paginate", "--slurp", endpoint])
    items: list[Any] = []
    for page in pages if isinstance(pages, list) else ():
        batch = page.get(key) if key and isinstance(page, dict) else page
        if isinstance(batch, list):
            items.extend(batch)
    return items


def _graphql_args(query: str, variables: Mapping[str, str | int | bool]) -> list[str]:
    """Build the `gh api graphql` arguments for *query* and its *variables*.

    `--field` reads a value that looks like a number, a boolean or `null` as
    that type. So a string variable travels as `--raw-field`: a repository named
    `2048` stays the string a `String!` variable expects. An integer or a
    boolean travels as `--field`, which keeps its GraphQL type. The query is a
    string too, and travels the same way.

    :param query: The GraphQL query string.
    :param variables: Query variables, by name.
    :return: The arguments to pass to {func}`run_gh_command`.
    """
    args = ["api", "graphql", "--raw-field", f"query={query}"]
    for name, value in variables.items():
        flag = "--raw-field" if isinstance(value, str) else "--field"
        args.extend([flag, f"{name}={value}"])
    return args


def gh_graphql(
    query: str, *, partial: bool = False, **variables: str | int | bool
) -> Any:
    """Run a one-shot GraphQL query through `gh`, and return its `data` envelope.

    The one-shot sibling of {func}`iter_graphql_nodes`, for the queries that
    read a handful of fields off a single object rather than walking a
    connection.

    :param query: The GraphQL query string.
    :param partial: Accept a partial answer. GitHub answers a query that fails
        only in part with the `data` it could resolve, beside its `errors`, and
        `gh` then exits non-zero. With *partial*, that `data` is returned when
        the failed command printed one: the fields that failed read as `null`.
    :param variables: Query variables. See `_graphql_args` for how each
        type travels.
    :return: The response's `data` object, unwrapped.
    :raises GhCommandError: When the `gh` invocation fails (see
        {func}`run_gh_command`), unless *partial* is set and the output still
        holds a `data` object.
    :raises GhOutputError: When the output is not JSON.
    """
    # A mutation can have run before the server failed, so only a query retries.
    is_query = not query.lstrip().startswith("mutation")
    try:
        response = gh_json(_graphql_args(query, variables), idempotent=is_query)
    except GhCommandError as error:
        if not partial:
            raise
        try:
            data = json.loads(error.stdout).get("data")
        except (json.JSONDecodeError, AttributeError):
            data = None
        if not isinstance(data, dict):
            raise
        logging.debug(f"GraphQL query failed in part, keeping its data: {error}")
        return data
    if not isinstance(response, dict):
        msg = f"GraphQL answered something other than an object: {response!r}"
        raise GhOutputError(msg)
    return response["data"]


def iter_graphql_nodes(
    query: str,
    connection_path: Sequence[str],
    variables: Mapping[str, str | int | bool] | None = None,
    *,
    page_size_var: str = "",
    page_size: int = 0,
) -> Iterator[dict[str, Any]]:
    """Iterate a GraphQL connection's nodes, following cursor pagination.

    The shared `gh api graphql` pagination loop: run the query, walk the
    response to the connection object, yield each node, then follow
    `pageInfo.hasNextPage`/`endCursor` until the connection is exhausted.
    The query must declare a `$cursor: String` variable and pass it as
    `after: $cursor`, and its connection must select
    `pageInfo { hasNextPage endCursor }`.

    Null nodes (which GitHub's `search` connection can emit) are skipped.

    :param query: The GraphQL query string.
    :param connection_path: Keys from the response's `data` object down to
        the connection (like `("search",)` or `("user",
        "sponsorshipsAsMaintainer")`).
    :param variables: Query variables. See `_graphql_args` for how each
        type travels.
    :param page_size_var: When set, inject the page size into this query
        variable on every request (the query then controls `first:` with
        it). Leave empty for queries with a hard-coded page size.
    :param page_size: Nodes requested per page; only used with
        *page_size_var*.
    :yields: Each node dict, in API order.
    :raises GhCommandError: When a `gh` invocation fails
        (see {func}`run_gh_command`).
    :raises GhOutputError: When a page is not JSON.
    """
    cursor: str | None = None
    while True:
        page_variables: dict[str, str | int | bool] = dict(variables or {})
        if page_size_var:
            page_variables[page_size_var] = page_size
        if cursor:
            page_variables["cursor"] = cursor

        response = gh_json(_graphql_args(query, page_variables))
        connection = (response.get("data") if isinstance(response, dict) else {}) or {}
        for key in connection_path:
            connection = connection.get(key) or {}

        for node in connection.get("nodes", []):
            if node:
                yield node

        page_info = connection.get("pageInfo", {})
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
