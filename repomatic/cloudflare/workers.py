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

"""Publish a built site to a Cloudflare Worker that serves static assets.

The site is never built by Cloudflare. CI renders the tree, and
{func}`wrangler_config` writes the one Wrangler config that carries it: the
assets directory, and the settings that make an assets-only Worker behave like
the Pages project it replaces. Nothing of the deploy lives in the repository,
and nothing lives server-side either: the next deploy rebuilds the config from
the same constants, so there is no state to drift.

The config declares no `routes`. The CI token holds a per-Worker role and
cannot change a route or a custom domain, so the attach-domain mode of
{func}`run_cloudflare_workers` sets them once, from a credential that can: a
local `wrangler login` session.

Backs the `cloudflare-workers` command, in the modes of {class}`WorkersMode`.
{mod}`repomatic.cloudflare.api` resolves the credential and the account. One
mode works on a built tree rather than on the Worker: {func}`nest` serves the
site under the folder `site.path-prefix` declares.
"""

from __future__ import annotations

import json
import tempfile
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from ..git_ops import GitError, head_sha
from ..github.outputs import AnnotationLevel, emit_annotation
from ..tooling.runner import run_tool
from . import api
from .api import CloudflareError, CloudflareHTTPError, Status, print_status
from .redirects import INLINE_COMMENT_REGEX, MAX_LINE_LENGTH, URL_REGEX, url_has_host

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Final


COMPATIBILITY_DATE: Final = "2026-12-01"
"""The Workers runtime date pinned in every generated config.

`wrangler deploy` refuses a config without one, and a date pinned in one
release would ride along with the config into every deploy. An assets-only
Worker runs no code, so the date changes nothing today. It is a baseline: when
the runtime grows a behavior this lane wants, raise the date deliberately, in
one place, in the same release that starts relying on it.
"""

HTML_HANDLING: Final = "auto-trailing-slash"
"""Serves `/page.html` at `/page` with a redirect, and `/dir` at `/dir/`.

The stock value, spelled out so the behaviour does not move when Cloudflare
renames a default: a `308` from Pages becomes a `307` here, and legacy links
land one hop further in either way.
"""

NOT_FOUND_HANDLING: Final = "404-page"
"""Serves the nearest `404.html` up the tree on a missing path.

The setting has no default page of its own, so this is what keeps a real
`404.html` answering the paths the site never had.
"""

PLACEHOLDER_PAGE: Final = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Site move in progress</title></head>
<body><p>This site is moving to a new host. It will be back shortly.</p></body>
</html>
"""
"""The single page `--create` deploys, which creates the Worker.

`workers_dev` stays false, so nobody can reach the placeholder: it exists to
give the Worker its name and its first version, and the first CI deploy
replaces it within minutes.
"""


class WorkersMode(StrEnum):
    """What one run of `cloudflare-workers` does, named after its flag."""

    ATTACH_DOMAIN = "attach-domain"
    """Point a domain at the Worker, through a custom domain or routes."""

    CREATE = "create"
    """Create the Worker when missing, with a one-page placeholder."""

    DEPLOY = "deploy"
    """Upload a built tree as the Worker's next version."""

    NEST = "nest"
    """Move a built site under the declared path prefix, before its upload."""


def wrangler_config(
    directory: Path, worker: str, account_id: str = ""
) -> dict[str, Any]:
    """The Wrangler config one deploy runs with, as plain data.

    ```{note}
    Each key replaces something the Pages project kept server-side:

    - `account_id` pins the account, so a token seeing several needs no
      `CLOUDFLARE_ACCOUNT_ID` of its own.
    - `assets.directory` is the built tree, uploaded as it stands: no build
      runs on Cloudflare, and `_redirects` and `_headers` are read from the
      root of the tree. The engine never serves those two files, so the
      upload needs no `.assetsignore`.
    - `workers_dev` stays false, so the Worker answers on no `*.workers.dev`
      hostname while it holds nothing but a placeholder.
    - `preview_urls` and `send_metrics` stay off: neither serves the site.
    ```

    :param directory: Built site, the assets the Worker will serve.
    :param worker: Worker name.
    :param account_id: The account, from
        {func}`repomatic.cloudflare.api.account`. Empty leaves the key out,
        which is what `--dry-run` runs with: no credential resolves an
        account, and the `--dry-run` of wrangler reads none.
    :return: The config, ready for `json.dumps`.
    """
    config: dict[str, Any] = {"name": worker}
    if account_id:
        config["account_id"] = account_id
    config.update(
        compatibility_date=COMPATIBILITY_DATE,
        assets={
            "directory": str(directory.resolve()),
            "html_handling": HTML_HANDLING,
            "not_found_handling": NOT_FOUND_HANDLING,
        },
        workers_dev=False,
        preview_urls=False,
        send_metrics=False,
    )
    return config


def _deploy_message(fallback: str) -> str:
    """The message a deploy carries: the commit SHA of the checkout.

    The SHA names the exact content a version holds, which the dashboard never
    shows otherwise. A checkout with no `HEAD` (a tarball, a fresh repository)
    falls back to *fallback*, since naming the deploy must not fail it.

    :param fallback: The message when no commit resolves.
    """
    try:
        return head_sha()
    except GitError:
        return fallback


def _run_wrangler(
    directory: Path,
    worker: str,
    account_id: str = "",
    message: str = "",
    *,
    dry_run: bool = False,
) -> int:
    """Deploy *directory* to *worker* through the pinned wrangler.

    Wrangler comes from {mod}`repomatic.tooling.runner` at its pinned version,
    with the cooldown and the checksums the registry carries. It reads its
    credential from the environment, `CLOUDFLARE_API_TOKEN`, or from the local
    `wrangler login` session, exactly as {func}`repomatic.cloudflare.api.api_token`
    does.

    :param directory: Built site, what the upload carries.
    :param worker: Worker name.
    :param account_id: The account, empty for a dry run.
    :param message: The deploy message, empty for none.
    :param dry_run: Pass wrangler its own `--dry-run`, which reads the assets,
        prints the size of the upload and stops. It reads no credential.
    :return: Wrangler's exit code.
    """
    config = wrangler_config(directory, worker, account_id)
    args = ["deploy"]
    if dry_run:
        args.append("--dry-run")
    if message:
        args.extend(("--message", message))
    with tempfile.TemporaryDirectory(prefix="repomatic-wrangler-") as tmp:
        # wrangler picks its parser from the file's extension, so the name
        # says JSON. The directory stays alive for the length of the run.
        config_file = Path(tmp) / "wrangler.json"
        config_file.write_text(json.dumps(config, indent=2) + "\n", encoding="UTF-8")
        args.extend(("--config", str(config_file)))
        return run_tool("wrangler", extra_args=args)


def _blocking_records(domain: str, zone: dict[str, Any], token: str) -> str | None:
    """The address records of *domain* in *zone*, comma-joined.

    A custom domain needs its hostname free of address records: Cloudflare
    writes its own. A leftover `CNAME` to `{project}.pages.dev` is the one
    this lane meets, left by the Pages setup the move retires.

    :return: The records, empty when the hostname holds none, or `None` when
        the credential cannot read them, as a `wrangler login` session holds
        no DNS scope.
    """
    try:
        records = api.call(f"/zones/{zone['id']}/dns_records?name={domain}", token)
    except CloudflareError:
        return None
    return ", ".join(
        f"{record['type']} {record['name']} -> {record['content']}"
        for record in records
        if record["type"] in {"A", "AAAA", "CNAME"}
    )


def _attach_custom_domain(
    worker: str, domain: str, zone: dict[str, Any], token: str, account: str
) -> int:
    """Make *domain* a custom domain of *worker*.

    Cloudflare writes the DNS record and the certificate itself, which the raw
    Pages API left undone. It refuses a hostname that holds an address record
    created in the zone, with code `100117`, whatever the override flags ask.
    A refusal names the record to delete by hand, or the hostname when the
    credential cannot read DNS records.

    :return: `0` when the domain is (or is now) attached, `1` otherwise.
    """
    try:
        attached = api.call(f"/accounts/{account}/workers/domains", token)
    except CloudflareError as error:
        attached = []
        # The list is a courtesy pre-check: the PUT below is the authoritative
        # step either way. Naming the failure keeps a skipped check from
        # reading as a clean one.
        print_status(
            Status.NOTE,
            f"could not list the account's custom domains"
            f" ({str(error).splitlines()[0]}), so an attached hostname goes"
            " straight to the attach call.",
        )
    entry = next(
        (
            candidate
            for candidate in attached
            if str(candidate.get("hostname", "")).lower() == domain.lower()
        ),
        None,
    )
    if entry is not None:
        held_by = entry.get("service")
        if held_by == worker:
            print_status(
                Status.OK, f"{domain} is already a custom domain of {worker!r}."
            )
            return 0
        print_status(
            Status.DRIFT,
            f"{domain} is a custom domain of worker {held_by!r}, not {worker!r}."
            " Detach it first, or point the domain at that worker's site.",
        )
        return 1

    body = {
        # What wrangler itself sends outside a terminal. It does not clear a
        # DNS record created in the zone: Cloudflare still refuses that one.
        "override_scope": True,
        "override_existing_origin": True,
        "override_existing_dns_record": True,
        "origins": [
            {
                "hostname": domain,
                "zone_id": zone["id"],
                "enabled": True,
                "previews_enabled": False,
            }
        ],
    }
    try:
        api.call(
            f"/accounts/{account}/workers/scripts/{worker}/domains/records",
            token,
            method="PUT",
            body=body,
        )
    except CloudflareError as error:
        blocking = _blocking_records(domain, zone, token)
        if blocking is None:
            hand = (
                f" This credential cannot read DNS records: if {domain} holds an"
                " A, AAAA or CNAME record, delete it in the DNS settings of the"
                " zone, and run this command again."
            )
        elif blocking:
            hand = f" Delete the record ({blocking}) and run this command again."
        else:
            hand = ""
        print_status(
            Status.NOTE,
            f"the API refused to attach {domain} to {worker!r}"
            f" ({str(error).splitlines()[0]}).{hand}",
        )
        return 1
    print_status(
        Status.OK,
        f"attached {domain} to {worker!r}. Cloudflare writes its DNS record and"
        " issues its certificate, which takes a few minutes.",
    )
    return 0


def _attach_routes(
    worker: str, domain: str, zone: dict[str, Any], token: str, prefix: str
) -> int:
    """Route *domain*/*prefix* to *worker*.

    The Worker answers two routes: `{domain}/{prefix}/*` for every page, and
    `{domain}/{prefix}` for its root, which no pattern rule of the splat
    reaches. The route forwards the path unchanged, so the Worker must serve
    the prefix itself: {func}`nest` moved the tree there.

    :return: `0` when both routes reach *worker*, `1` otherwise.
    """
    patterns = (f"{domain}/{prefix}/*", f"{domain}/{prefix}")
    routes = api.call(f"/zones/{zone['id']}/workers/routes", token)
    for pattern in patterns:
        held = next(
            (route for route in routes if route.get("pattern") == pattern), None
        )
        if held is None:
            created = api.call(
                f"/zones/{zone['id']}/workers/routes",
                token,
                method="POST",
                body={"pattern": pattern, "script": worker},
            )
            print_status(Status.OK, f"added route {created['pattern']} to {worker!r}.")
        elif held.get("script") == worker:
            print_status(Status.OK, f"route {pattern} already reaches {worker!r}.")
        else:
            print_status(
                Status.DRIFT,
                f"route {pattern} is held by worker {held.get('script')!r}."
                " Delete that route, or the Worker holding it, then run this"
                " command again.",
            )
            return 1
    return 0


def _attach_domain(
    worker: str, domain: str, token: str, account: str, prefix: str
) -> int:
    """Serve the site of *worker* at *domain*.

    Without *prefix*, the domain becomes a custom domain of the Worker, so it
    serves the root of its host. With one, the Worker gets the routes of the
    prefix instead, and the site that serves the root of the host keeps its
    own custom domain.

    Both halves need zone rights the CI token does not carry, so this runs from
    a local `wrangler login` session.

    :param worker: Worker name.
    :param domain: The hostname to serve the site at.
    :param token: The credential, from
        {func}`repomatic.cloudflare.api.api_token`.
    :param account: The account, from {func}`repomatic.cloudflare.api.account`.
    :param prefix: `site.path-prefix`, empty for a custom domain.
    :return: Exit code: `0` when the domain reaches the Worker, `1` on a step
        left to do by hand.
    """
    zone = api.zone_for(domain, token)
    if zone is None:
        print_status(
            Status.NOTE,
            f"could not read the zone of {domain}, so it is left alone. Run"
            " this from a `wrangler login` session, which can read zones.",
        )
        return 1
    if prefix:
        return _attach_routes(worker, domain, zone, token, prefix)
    return _attach_custom_domain(worker, domain, zone, token, account)


def _create_if_missing(worker: str) -> int:
    """Create the Worker *worker*, unless it exists.

    Creating a Worker needs product-level rights, so this runs from a local
    `wrangler login` session rather than the CI token. The placeholder deploy
    gives the Worker its name and its first version; the first CI deploy
    replaces the version, and nothing else creates the Worker.

    :param worker: Worker name.
    :return: Exit code: `0` when the Worker exists, else wrangler's.
    :raises CloudflareHTTPError: When the probe meets any refusal but `404`.
    """
    token = api.api_token()
    account = api.account(token, worker)
    try:
        api.call(f"/accounts/{account}/workers/services/{worker}", token)
    except CloudflareHTTPError as error:
        if error.status != 404:
            raise
    else:
        print_status(Status.OK, f"worker {worker!r} already exists.")
        return 0

    with tempfile.TemporaryDirectory(prefix="repomatic-worker-") as tmp:
        (Path(tmp) / "index.html").write_text(PLACEHOLDER_PAGE, encoding="UTF-8")
        print_status(
            Status.OK,
            f"deploying a one-page placeholder as the first version of"
            f" {worker!r}, which creates the Worker.",
        )
        return _run_wrangler(
            Path(tmp),
            worker,
            account,
            message=_deploy_message("repomatic cloudflare-workers --create"),
        )


def run_cloudflare_workers(
    worker: str,
    mode: WorkersMode,
    *,
    directory: Path | None = None,
    domain: str = "",
    prefix: str = "",
    dry_run: bool = False,
) -> int:
    """Drive one mode of the Workers lane for *worker*.

    :param worker: Worker name.
    :param mode: What to do with the Worker.
    :param directory: The built site, for {attr}`WorkersMode.DEPLOY`.
    :param domain: The hostname {attr}`WorkersMode.ATTACH_DOMAIN` serves the
        site at.
    :param prefix: `site.path-prefix`, which decides how
        {attr}`WorkersMode.ATTACH_DOMAIN` reaches *domain*.
    :param dry_run: Build the deploy bundle and upload nothing, for
        {attr}`WorkersMode.DEPLOY`, through the `--dry-run` of wrangler.
        Resolves no account and reads no credential.
    :return: Exit code: `0` clean, `1` on a step left to do by hand, else
        wrangler's.
    :raises ValueError: For {attr}`WorkersMode.NEST`, which works on a built
        tree and not on the Worker: see {func}`run_nest`. For a deploy with no
        *directory*.

    ```{todo}
    When the first `dirhtml` site moves, check that a legacy `/page.html`
    link lands on `/page/`. If it answers `404`, `--deploy` must add the
    rules `/index.html / 301`, `/*/index.html /:splat/ 301` and
    `/*.html /:splat/ 301`, in that order, to the built `_redirects` through
    the `_merge_redirects` helper of {mod}`repomatic.cloudflare.r2`.
    ```
    """
    if mode is WorkersMode.CREATE:
        return _create_if_missing(worker)

    if mode is WorkersMode.ATTACH_DOMAIN:
        token = api.api_token()
        account = api.account(token, worker)
        return _attach_domain(worker, domain, token, account, prefix)

    if mode is not WorkersMode.DEPLOY:
        msg = f"the {mode} mode works on a built tree: call run_nest() instead."
        raise ValueError(msg)
    if directory is None:
        msg = f"the {mode} mode needs the built site as its directory."
        raise ValueError(msg)
    if dry_run:
        print_status(
            Status.OK, "dry run: no credential, no account lookup and no upload."
        )
        return _run_wrangler(directory, worker, dry_run=True)

    token = api.api_token()
    account = api.account(token, worker)
    expiry_warning = api.token_expiry_warning(token, account)
    if expiry_warning:
        emit_annotation(AnnotationLevel.WARNING, expiry_warning)
    return _run_wrangler(
        directory,
        worker,
        account,
        message=_deploy_message("repomatic cloudflare-workers --deploy"),
    )


def _under(prefix: str, path: str) -> str:
    """Put *path*, a path of the site, under *prefix*.

    The engine adds a missing leading slash to a `_redirects` source, so such a
    source moves the same way.
    """
    return f"/{prefix}/{path.removeprefix('/')}"


def prefix_redirects(text: str, prefix: str) -> str:
    """Move every path of a `_redirects` file under *prefix*.

    A source is a path of the site, so it moves. A destination moves when it
    is a path, and stays as written when it is an absolute URL, which names a
    host of its own. A rule keeps its status and loses its inline comment.

    Each line the engine skips stays as it is: a blank line, a comment, a line
    over the length limit, a line with the wrong number of fields, and a rule
    with an absolute source. The prefix holds no `*` and no `:`, so each rule
    stays exact or dynamic, and the budgets of
    {mod}`repomatic.cloudflare.redirects` keep the same rules. Only the length
    of a line grows: {func}`nest` checks it.

    :param text: The `_redirects` file of the built site.
    :param prefix: `site.path-prefix`, like `app`.
    :return: The file with its paths under `/app/`, for the prefix `app`.
    """
    lines = []
    for raw in text.split("\n"):
        line = raw.strip()
        tokens = INLINE_COMMENT_REGEX.sub("", line).split()
        if (
            line.startswith("#")
            or len(line) > MAX_LINE_LENGTH
            or not 2 <= len(tokens) <= 3
            or url_has_host(tokens[0])
        ):
            lines.append(raw)
            continue
        source, destination, *status = tokens
        if destination.startswith("/"):
            destination = _under(prefix, destination)
        lines.append(" ".join((_under(prefix, source), destination, *status)))
    return "\n".join(lines)


def prefix_headers(text: str, prefix: str) -> str:
    """Move the path of every `_headers` rule under *prefix*.

    A rule opens with a line the engine reads as its path: a path of the site,
    or an absolute URL, whose path moves while its host stays. Header lines,
    comments, blank lines and the lines over the length limit stay as they are.

    :param text: The `_headers` file of the built site.
    :param prefix: `site.path-prefix`, like `app`.
    :return: The file with its rule paths under `/app/`, for the prefix `app`.
    """
    lines = []
    for raw in text.split("\n"):
        line = raw.strip()
        url = URL_REGEX.match(line)
        if len(line) > MAX_LINE_LENGTH:
            lines.append(raw)
        elif line.startswith("/"):
            lines.append(_under(prefix, line))
        elif url:
            lines.append(f"https://{url['host']}{_under(prefix, url['path'])}")
        else:
            lines.append(raw)
    return "\n".join(lines)


RULE_FILES: Final = {"_headers": prefix_headers, "_redirects": prefix_redirects}
"""The rule files of a site, each with the function that moves its paths.

The Workers static-assets engine reads them at the root of the assets
directory only, so {func}`nest` moves them back there.
"""


def _overflowing(before: str, after: str) -> list[int]:
    """Number the lines that *after* pushes over the length the engine reads.

    The engine ignores a longer line without a word, so the rule on it stops
    working.
    """
    return [
        number
        for number, (old, new) in enumerate(
            zip(before.split("\n"), after.split("\n"), strict=True), start=1
        )
        if len(new.strip()) > MAX_LINE_LENGTH >= len(old.strip())
    ]


def _is_nested(root: Path, prefix: str) -> bool:
    """Whether *root* holds the site under *prefix* already.

    That is the tree {func}`nest` leaves: each folder of the prefix holds the
    next one alone, and the root holds the rule files beside it.
    """
    folder, beside = root, frozenset(RULE_FILES)
    for name in prefix.split("/"):
        if {entry.name for entry in folder.iterdir()} - beside != {name}:
            return False
        folder, beside = folder / name, frozenset()
        if not folder.is_dir():
            return False
    return True


def nest(root: Path, prefix: str) -> tuple[str, ...] | None:
    """Move the built site in *root* under *prefix*, and its rule files back up.

    A site can share its host with another one. The site's own Worker then
    carries the route `{host}/{prefix}/*`, which forwards each request under
    the prefix at the same path: nothing strips the prefix. So the Worker must
    serve the prefix itself, like `/app/` for the prefix `app`, which is what
    moving the tree into an `app` folder does.

    ```{note}
    Each step keeps one behavior of the site:

    - **The rule files go back to the root.** The static-assets engine reads
      `_redirects` and `_headers` there only. Every page moved under the
      prefix, so every path of the rules moves too: see {func}`prefix_redirects`
      and {func}`prefix_headers`.
    - **The `404.html` stays with the pages.** The engine answers a missing
      path with the nearest `404.html` up the tree, which is the one under the
      prefix for each path there. A path outside the prefix gets a plain
      `404`: the root has no `404.html` to serve.
    - **Nothing moves before each rule file is checked.** A longer path can
      push a rule over the line length the engine reads, and the engine then
      ignores the rule without a word. Such a rule stops the command, and the
      tree stays as it was.
    - **A second run changes nothing.** A root that holds the prefix folder
      and the rule files alone is nested already.
    ```

    :param root: Built site, as `wrangler deploy` uploads it.
    :param prefix: `site.path-prefix`, like `app` or `docs/v2`.
    :return: The rule files moved back to *root*. `None` when *root* already
        held the site under *prefix*, which leaves it as it was.
    :raises ValueError: When the prefix pushes a rule over the line length the
        engine reads.
    """
    if _is_nested(root, prefix):
        return None
    rewritten: dict[str, str] = {}
    for name, rewrite in RULE_FILES.items():
        path = root / name
        if not path.is_file():
            continue
        before = path.read_text(encoding="UTF-8")
        after = rewrite(before, prefix)
        overflow = _overflowing(before, after)
        if overflow:
            numbers = ", ".join(map(str, overflow))
            msg = (
                f"Under /{prefix}/, line(s) {numbers} of {path} would be over"
                f" {MAX_LINE_LENGTH} characters, and the engine ignores a longer"
                " line. Shorten them. Nothing moved."
            )
            raise ValueError(msg)
        rewritten[name] = after

    entries = list(root.iterdir())
    folder = root / f".nest-{uuid4().hex}"
    folder.mkdir()
    for entry in entries:
        entry.rename(folder / entry.name)
    target = root / prefix
    target.parent.mkdir(parents=True, exist_ok=True)
    folder.rename(target)
    for name, text in rewritten.items():
        (root / name).write_text(text, encoding="UTF-8")
        (target / name).unlink()
    return tuple(rewritten)


def run_nest(root: Path, prefix: str) -> None:
    """Serve the built site in *root* under *prefix*, and print what moved.

    :param root: Built site, before `wrangler deploy` uploads it.
    :param prefix: `site.path-prefix`. Empty leaves *root* as it is.
    :raises ValueError: See {func}`nest`.
    """
    if not prefix:
        print_status(Status.OK, f"no site.path-prefix declared: {root} stays as it is.")
        return
    moved = nest(root, prefix)
    if moved is None:
        print_status(Status.OK, f"{root} already serves the site under /{prefix}/.")
        return
    print_status(Status.OK, f"moved the site in {root} under /{prefix}/.")
    for name in moved:
        print_status(
            Status.OK, f"moved {name} back to {root}, with its paths under /{prefix}/."
        )
