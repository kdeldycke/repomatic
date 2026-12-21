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
"""Site commands of the `repomatic` CLI: Cloudflare hosting and Sphinx docs.

{data}`repomatic.cli.main.COMMANDS` registers each command here, and files it
under its help section.
"""

from __future__ import annotations

import logging

from click_extra import (
    ClickException,
    UsageError,
    dir_path,
    echo,
    get_tool_config,
    option,
    pass_context,
)

from ..cloudflare.api import CloudflareError, resolve_worker
from ..cloudflare.r2 import ASSETS_LIMIT_LABEL, R2Mode, run_cloudflare_r2, run_offload
from ..cloudflare.workers import WorkersMode, run_cloudflare_workers, run_nest
from ..docs import DocsPhase, PhaseStatus, update_docs
from ..github.outputs import emit_report
from .main import report_options, subcommand

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Mapping
    from enum import StrEnum
    from pathlib import Path
    from typing import TypeVar

    from click_extra import Context

    ModeT = TypeVar("ModeT", bound=StrEnum)


def _one_mode(given: Mapping[ModeT, bool]) -> ModeT:
    """Return the one mode the flags of a command select.

    :param given: Whether the flag of each mode is on, keyed by the mode,
        which is named after its flag.
    :raises click.UsageError: When no flag, or more than one, is on.
    """
    selected = [mode for mode, active in given.items() if active]
    if len(selected) != 1:
        flags = ", ".join(f"--{mode}" for mode in given)
        got = ", ".join(f"--{mode}" for mode in selected) or "none"
        msg = f"Pick exactly one of {flags}. Got: {got}."
        raise UsageError(msg)
    return selected[0]


def _worker(worker: str | None) -> str:
    """Name the Worker a command acts on.

    :raises click.UsageError: When neither `--worker`, the configuration nor
        the repository names one.
    """
    resolved = resolve_worker(worker)
    if not resolved:
        msg = (
            "No Worker name: pass --worker or set [tool.repomatic]"
            " site.cloudflare-worker."
        )
        raise UsageError(msg)
    return resolved


def _update_docs_help() -> str:
    """Write the help of `update-docs`, listing the phases from their registry.

    A `\\b` line keeps Click from flowing the numbered list into one paragraph.
    """
    phases = list(enumerate(DocsPhase, start=1))
    checked = " and ".join(str(index) for index, phase in phases if phase.checks)
    listing = "\n".join(f"{index}. {phase.description}" for index, phase in phases)
    check_note = (
        f"With --check, only phases {checked} run, in their own check modes:"
        " they report out-of-date content and write nothing. The update script"
        " must accept a --check flag to take part."
    )
    return "\n\n".join((
        "Regenerate the Sphinx API pages and the dynamic content of the docs.",
        "Runs these phases in order, and stops at the first one that fails:",
        f"\b\n{listing}",
        check_note,
        "The phases read their settings from [tool.repomatic.docs].",
    ))


@subcommand(
    short_help="Deploy a built site to a Cloudflare Worker",
    examples=(
        (
            "In CI: deploy the built site as the Worker's next version",
            "repomatic cloudflare-workers --deploy ./docs/_build",
        ),
        (
            "Check the generated config without a credential or an upload",
            "repomatic cloudflare-workers --deploy ./docs/_build --dry-run",
        ),
        (
            (
                "Create the Worker if missing, from a `wrangler login` session;"
                " an existing one is left alone"
            ),
            "repomatic cloudflare-workers --create --worker my-site",
        ),
        (
            "Serve the Worker at a domain, custom domain or routes included",
            "repomatic cloudflare-workers --attach-domain example.com",
        ),
        (
            "In CI, before the upload: move the site under site.path-prefix",
            "repomatic cloudflare-workers --nest ./docs/_build",
        ),
    ),
)
@option(
    "--worker",
    default=None,
    help=(
        "Cloudflare Worker to deploy to. Defaults to [tool.repomatic]"
        " site.cloudflare-worker, then to the repository name in lowercase,"
        " with dashes for its other characters."
    ),
)
@option(
    "--deploy",
    "deploy_directory",
    metavar="DIRECTORY",
    type=dir_path(exists=True, readable=True, resolve_path=True),
    default=None,
    help=(
        "Upload the built site in DIRECTORY as the Worker's next version."
        " The Wrangler config is generated, so nothing of the deploy lives in"
        " the repository. Warns a month before the API token expires, which"
        " Cloudflare never signals itself."
    ),
)
@option(
    "--dry-run",
    is_flag=True,
    help=(
        "With --deploy: build the upload bundle and upload nothing, through"
        " the --dry-run of wrangler. Resolves no account and reads no"
        " credential."
    ),
)
@option(
    "--create",
    is_flag=True,
    help=(
        "Create the Worker when missing, with a one-page placeholder. Needs"
        " product-level rights, so run it from a `wrangler login` session."
        " An existing Worker is left alone, so re-running is safe."
    ),
)
@option(
    "--attach-domain",
    metavar="DOMAIN",
    default=None,
    help=(
        "Serve the site at DOMAIN: a custom domain of the Worker without"
        " site.path-prefix, else the routes DOMAIN/prefix/* and DOMAIN/prefix."
        " Needs zone rights, so run it from a `wrangler login` session."
    ),
)
@option(
    "--nest",
    metavar="DIRECTORY",
    type=dir_path(exists=True, readable=True, resolve_path=True),
    default=None,
    help=(
        "Move the built site in DIRECTORY under [tool.repomatic]"
        " site.path-prefix, for a Worker that serves it there. _redirects and"
        " _headers go back to DIRECTORY, where the static-assets engine reads"
        " them, with their paths under the prefix. Without a prefix, change"
        " nothing."
    ),
)
@pass_context
def cloudflare_workers(
    ctx: Context,
    worker: str | None,
    deploy_directory: Path | None,
    dry_run: bool,
    create: bool,
    attach_domain: str | None,
    nest: Path | None,
) -> None:
    """Deploy a built site to a Cloudflare Worker that serves static assets.

    The Worker's Wrangler config is generated on each run: the assets
    directory, the pinned compatibility date, and the settings that make an
    assets-only Worker serve the site. Nothing of the deploy lives in the
    repository, and nothing lives server-side either, so there is no state to
    drift.

    Credentials come from CLOUDFLARE_API_TOKEN, falling back to the OAuth
    token a local `wrangler login` stored. The account resolves from the
    credential at run time, or from the CLOUDFLARE_ACCOUNT_ID variable when
    the token cannot name it.

    --nest works on a built site instead, before its upload, and reads no
    credential: it serves the site under [tool.repomatic] site.path-prefix.
    """
    mode = _one_mode({
        WorkersMode.ATTACH_DOMAIN: bool(attach_domain),
        WorkersMode.CREATE: create,
        WorkersMode.DEPLOY: deploy_directory is not None,
        WorkersMode.NEST: nest is not None,
    })
    if dry_run and mode is not WorkersMode.DEPLOY:
        msg = "--dry-run belongs to --deploy: it builds the upload and stops."
        raise UsageError(msg)
    config = get_tool_config(ctx)
    if nest is not None:
        try:
            run_nest(nest, config.site_path_prefix)
        except ValueError as error:
            raise ClickException(str(error)) from error
        return
    name = _worker(worker)
    try:
        exit_code = run_cloudflare_workers(
            name,
            mode,
            directory=deploy_directory,
            domain=attach_domain or "",
            prefix=config.site_path_prefix,
            dry_run=dry_run,
        )
    except (CloudflareError, ValueError) as error:
        raise ClickException(str(error)) from error
    ctx.exit(exit_code)


@subcommand(
    short_help="Serve site files over the assets size limit from Cloudflare R2",
    examples=(
        (
            "In CI, between the build and `wrangler deploy`",
            "repomatic cloudflare-r2 --offload ./docs/_build",
        ),
        (
            "Write the offload table to the step summary of a GitHub Actions run",
            (
                "repomatic cloudflare-r2 --offload ./docs/_build"
                ' --output "$GITHUB_STEP_SUMMARY"'
            ),
        ),
        (
            "Create the bucket and attach its domain, or converge an existing one",
            "repomatic cloudflare-r2 --create",
        ),
        (
            "Compare the live bucket against the declared state",
            "repomatic cloudflare-r2 --check",
        ),
    ),
)
@option(
    "--worker",
    default=None,
    help=(
        "Cloudflare Worker of the site, which resolves the account."
        " Defaults to [tool.repomatic] site.cloudflare-worker, then to the"
        " repository name in lowercase, with dashes for its other characters."
    ),
)
@option(
    "--offload",
    metavar="DIRECTORY",
    type=dir_path(exists=True, readable=True, resolve_path=True),
    default=None,
    help=(
        f"Move every file over {ASSETS_LIMIT_LABEL} out of the built site in"
        " DIRECTORY, to the bucket, and redirect its path there in"
        " DIRECTORY/_redirects. Without a bucket, drop the file with an error."
        " Exits 1 when it drops a file, with the rest of DIRECTORY still ready"
        " to deploy."
    ),
)
@option(
    "--create",
    is_flag=True,
    help=(
        "Create the bucket when missing, attach the domain with TLS 1.2 at"
        " least, and turn the r2.dev URL off. Re-running is safe."
    ),
)
@option(
    "--check",
    is_flag=True,
    help="Compare the live bucket against the declared state; exit 1 on drift.",
)
@report_options(
    "Write the --offload table, one row per file over the limit, to this file."
)
@pass_context
def cloudflare_r2(
    ctx: Context,
    worker: str | None,
    offload: Path | None,
    create: bool,
    check: bool,
    output: Path | None,
    output_format: str,
) -> None:
    """Serve a static site's files over the assets size limit from Cloudflare R2.

    Workers static assets reject any file over 25 MiB. --offload moves each
    such file from the built site to the bucket that [tool.repomatic]
    site.cloudflare-r2-bucket declares, and redirects its path to the copy.
    Without a bucket, or when a file cannot move, the file is dropped with an
    error annotation and the command exits 1. The rest of the tree stays ready
    to deploy, so everything else can still publish.

    Uploads use a key pair limited to the bucket, from
    CLOUDFLARE_R2_ACCESS_KEY_ID and CLOUDFLARE_R2_SECRET_ACCESS_KEY. --create
    and --check manage the bucket through the REST API, with
    CLOUDFLARE_API_TOKEN or a local `wrangler login`. The account resolves
    from the credential, or from the CLOUDFLARE_ACCOUNT_ID variable.
    """
    mode = _one_mode({
        R2Mode.CHECK: check,
        R2Mode.CREATE: create,
        R2Mode.OFFLOAD: offload is not None,
    })
    config = get_tool_config(ctx)
    bucket = config.site_cloudflare_r2_bucket
    domain = config.site_cloudflare_r2_domain

    if offload is not None:
        report = run_offload(
            offload, bucket=bucket, domain=domain, worker=_worker(worker)
        )
        emit_report(report.markdown(), output, output_format, key="offload_report")
        ctx.exit(report.exit_code)

    if not bucket:
        msg = (
            "No bucket declared: set [tool.repomatic] site.cloudflare-r2-bucket"
            " and site.cloudflare-r2-domain."
        )
        raise UsageError(msg)
    name = _worker(worker)
    try:
        exit_code = run_cloudflare_r2(name, bucket, domain, mode)
    except CloudflareError as error:
        raise ClickException(str(error)) from error
    ctx.exit(exit_code)


@subcommand(
    short_help="Regenerate Sphinx API docs and dynamic content",
    help=_update_docs_help(),
)
@option(
    "--check",
    is_flag=True,
    default=False,
    help="Report out-of-date self-updating content and exit non-zero, without "
    "writing anything. For CI drift detection.",
)
@pass_context
def update_docs_cmd(ctx: Context, check: bool) -> None:
    """Regenerate the Sphinx API pages and the dynamic content of the docs.

    The command's help comes from _update_docs_help(), which lists the phases.
    """
    try:
        results = update_docs(get_tool_config(ctx), check=check)
    except ValueError as error:
        raise ClickException(str(error)) from error

    drifted: list[str] = []
    for result in results:
        if result.status is PhaseStatus.FAILED:
            raise ClickException(result.message)
        if result.status is PhaseStatus.DRIFT:
            drifted.append(result.message)
        elif result.status is PhaseStatus.SKIPPED:
            logging.info(result.message)
        elif result.message:
            echo(result.message)

    if not check or not results:
        return
    if drifted:
        msg = (
            f"Documentation is out of date ({', '.join(drifted)})."
            " Run `repomatic update-docs`."
        )
        raise ClickException(msg)
    echo("Documentation is up to date.")
