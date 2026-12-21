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

"""Tests for the Cloudflare API client and the Workers deploy lane.

Everything runs against stand-ins for the two network seams, `api.call` and
`run_tool`: the value is in the config generation, the credential resolution
and the attach-domain decisions, none of which needs a live account to prove.
The transport tests stub one layer lower, at the `urlopen` that
{func}`repomatic.http.request` calls.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from email.message import Message
from http.client import RemoteDisconnected
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from click.testing import CliRunner

from repomatic.cli.main import repomatic
from repomatic.cloudflare import api
from repomatic.cloudflare.api import (
    WRANGLER_CONFIG_FILE,
    CloudflareError,
    CloudflareHTTPError,
    Status,
    account,
    api_token,
    print_status,
    resolve_worker,
    token_expiry_warning,
    wrangler_config_paths,
)
from repomatic.cloudflare.redirects import MAX_LINE_LENGTH, parse_redirects
from repomatic.cloudflare.workers import (
    PLACEHOLDER_PAGE,
    WorkersMode,
    _deploy_message,
    nest,
    prefix_headers,
    prefix_redirects,
    run_cloudflare_workers,
    run_nest,
    wrangler_config,
)
from repomatic.config import Config, publish_config
from repomatic.git_ops import GitError
from tests.conftest import FakeResponse

WORKER = "papaya-site"

ACCOUNT = "account-under-test"
"""The account the stand-ins resolve, so `CLOUDFLARE_ACCOUNT_ID` stays unset."""

SOLO_ACCOUNT = [{"id": ACCOUNT, "name": "Test"}]
"""What `/accounts` answers in the stand-ins: one account, so the
credential resolves its target without any Worker probing."""


@pytest.fixture
def credentials(monkeypatch):
    """Environment credentials, so no code path goes looking for wrangler's."""
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "token-under-test")


def _api(worker_exists, calls=None, verify_token=True):
    """An `api.call` stand-in answering the Workers lane's questions.

    Token-verify endpoints answer like an account credential with no expiry
    recorded, which keeps the expiry warning out of tests not about it.
    """

    def call(path, token, method="GET", body=None):
        if calls is not None:
            calls.append((method, path, body))
        if path == "/accounts":
            return SOLO_ACCOUNT
        if path.endswith("/tokens/verify"):
            if not verify_token:
                raise CloudflareHTTPError(f"GET {path} failed: HTTP 401", 401)
            return {"id": "token-id", "status": "active"}
        if path.endswith(f"/workers/services/{WORKER}"):
            if not worker_exists:
                raise CloudflareHTTPError(f"GET {path} failed: HTTP 404", 404)
            return {"id": WORKER}
        raise AssertionError(f"unexpected call: {path}")

    return call


# ----- The generated config


def test_wrangler_config_names_every_setting_the_deploy_needs(tmp_path):
    """The config replaces the state the Pages project kept server-side."""
    config = wrangler_config(tmp_path, WORKER, ACCOUNT)
    assert config == {
        "name": WORKER,
        "account_id": ACCOUNT,
        "compatibility_date": "2026-12-01",
        "assets": {
            "directory": str(tmp_path.resolve()),
            "html_handling": "auto-trailing-slash",
            "not_found_handling": "404-page",
        },
        "workers_dev": False,
        "preview_urls": False,
        "send_metrics": False,
    }


def test_wrangler_config_omits_the_account_of_a_dry_run(tmp_path):
    """A dry run resolves no credential, so it pins no account either."""
    config = wrangler_config(tmp_path, WORKER)
    assert "account_id" not in config


def test_wrangler_config_declares_no_routes(tmp_path):
    """The CI token cannot change routes, and the attach step sets them once."""
    assert "routes" not in wrangler_config(tmp_path, WORKER, ACCOUNT)


@pytest.mark.repo_maintenance
def test_deploy_message_names_the_checkout_commit():
    """The message tells the dashboard which content a version holds.

    A checkout is the only place a commit resolves: the sdist cell runs from
    an extracted archive, where the fallback of
    `test_deploy_message_falls_back_when_no_commit_resolves` is the behavior
    under test instead.
    """
    sha = _deploy_message("fallback")
    assert sha
    assert sha != "fallback"


def test_deploy_message_falls_back_when_no_commit_resolves():
    """A checkout with no `HEAD` still deploys, with a plain message."""
    defused = GitError(128, ["git", "rev-parse"], "", "not a repository")
    with patch("repomatic.cloudflare.workers.head_sha", side_effect=defused):
        assert _deploy_message("fallback") == "fallback"


# ----- The deploy mode


@pytest.fixture
def deployed(monkeypatch, tmp_path):
    """Record what `run_tool` was called with, and answer like wrangler.

    Returns the calls as `(name, args, config, index)` quadruples: the
    generated config and the placeholder page are read when wrangler would
    read them, because the temporary files they name are gone by the time an
    assertion runs.
    """
    calls: list = []

    def fake_run_tool(name: str, extra_args: tuple[str, ...] = (), **kwargs):
        args = list(extra_args)
        path = Path(args[args.index("--config") + 1])
        config = json.loads(path.read_text(encoding="UTF-8"))
        page = Path(config["assets"]["directory"]) / "index.html"
        index = page.read_text(encoding="UTF-8") if page.is_file() else None
        calls.append((name, args, config, index))
        return 0

    monkeypatch.setattr("repomatic.cloudflare.workers.run_tool", fake_run_tool)
    return calls


def test_deploy_uploads_through_wrangler_with_the_resolved_account(
    credentials, deployed, tmp_path
):
    with patch.object(api, "call", side_effect=_api(True)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.DEPLOY, directory=tmp_path
        )
    assert exit_code == 0
    ((name, args, config, index),) = deployed
    assert name == "wrangler"
    assert args[0] == "deploy"
    assert "--dry-run" not in args
    assert "--message" in args
    assert config["account_id"] == ACCOUNT
    assert config["assets"]["directory"] == str(tmp_path.resolve())
    assert index is None


def test_deploy_dry_run_resolves_no_credential(credentials, deployed, tmp_path):
    """The one mode that runs with no account lookup and no token check.

    Wrangler gets its own `--dry-run`: without it, wrangler authenticates from
    the environment or a `wrangler login` session, and uploads the tree.
    """

    def explode(*args, **kwargs):
        raise AssertionError("a dry run resolves no credential")

    with (
        patch.object(api, "api_token", side_effect=explode),
        patch.object(api, "account", side_effect=explode),
        patch.object(api, "token_expiry_warning", side_effect=explode),
    ):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.DEPLOY, directory=tmp_path, dry_run=True
        )
    assert exit_code == 0
    ((name, args, config, _index),) = deployed
    assert name == "wrangler"
    assert args[:2] == ["deploy", "--dry-run"]
    assert "account_id" not in config


def test_deploy_warns_a_month_before_the_token_expires(
    credentials, deployed, tmp_path, capsys
):
    """The annotation is what a red-run-free rotation calendar rides on."""
    with (
        patch.object(api, "call", side_effect=_api(True)),
        patch.object(
            api,
            "token_expiry_warning",
            return_value="the API token expires in 5 days. Rotate now.",
        ),
    ):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.DEPLOY, directory=tmp_path
        )
    assert exit_code == 0
    assert "::warning::the API token expires in 5 days." in capsys.readouterr().out


def test_deploy_warns_when_the_token_expiry_is_unreadable(
    credentials, deployed, tmp_path, capsys
):
    """The deploy goes on: an unreadable expiry costs the countdown, not the run."""
    with patch.object(api, "call", side_effect=_api(True, verify_token=False)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.DEPLOY, directory=tmp_path
        )
    assert exit_code == 0
    assert deployed
    assert (
        "::warning::cannot read the API token's expiry (account endpoint: HTTP 401,"
        " user endpoint: HTTP 401)"
    ) in capsys.readouterr().out


def test_nest_mode_uploads_nothing(credentials, deployed, tmp_path):
    """The nest mode moves a built tree, so it never reaches the deploy."""
    with (
        patch.object(api, "call", side_effect=_api(True)),
        pytest.raises(ValueError, match=r"call run_nest\(\) instead"),
    ):
        run_cloudflare_workers(WORKER, WorkersMode.NEST, directory=tmp_path)
    assert not deployed


# ----- The create mode


def test_create_deploys_a_placeholder_when_the_worker_is_missing(
    credentials, deployed, tmp_path
):
    """Nothing else creates the Worker, and the placeholder is unreachable."""
    with patch.object(api, "call", side_effect=_api(False)):
        exit_code = run_cloudflare_workers(WORKER, WorkersMode.CREATE)
    assert exit_code == 0
    ((name, _args, config, index),) = deployed
    assert name == "wrangler"
    assert config["name"] == WORKER
    assert config["account_id"] == ACCOUNT
    assert index == PLACEHOLDER_PAGE


def test_create_leaves_an_existing_worker_alone(credentials, deployed, capsys):
    """Idempotent: a re-run reports the Worker and uploads nothing."""
    with patch.object(api, "call", side_effect=_api(True)):
        exit_code = run_cloudflare_workers(WORKER, WorkersMode.CREATE)
    assert exit_code == 0
    assert not deployed
    assert f"worker {WORKER!r} already exists." in capsys.readouterr().out


def test_create_still_fails_on_a_non_404_refusal(credentials, deployed):
    """A 403 is not 'missing': it must surface, not trigger a deploy."""

    def refuse(path, token, method="GET", body=None):
        raise CloudflareHTTPError(f"GET {path} failed: HTTP 403", 403)

    with (
        patch.object(api, "call", side_effect=refuse),
        pytest.raises(CloudflareHTTPError, match="HTTP 403"),
    ):
        run_cloudflare_workers(WORKER, WorkersMode.CREATE)
    assert not deployed


# ----- The attach-domain mode


ZONE = {"id": "zone-under-test", "name": "example.com"}


def _domain_api(state, calls=None):
    """An `api.call` stand-in for the attach-domain paths, recording writes.

    Serves the custom-domain list, the custom-domain attach, the zone routes
    and the DNS records the blocking-record report reads.
    """
    domains: list = list(state.get("domains", []))
    routes: list = list(state.get("routes", []))
    records: list = list(state.get("records", []))
    attach_refuses = bool(state.get("attach_refuses", False))
    dns_refuses = bool(state.get("dns_refuses", False))

    def call(path, token, method="GET", body=None):
        if calls is not None:
            calls.append((method, path, body))
        if path == "/accounts":
            return SOLO_ACCOUNT
        if path == f"/accounts/{ACCOUNT}/workers/domains":
            return list(domains)
        if (
            path == f"/accounts/{ACCOUNT}/workers/scripts/{WORKER}/domains/records"
            and method == "PUT"
        ):
            assert body is not None
            if attach_refuses:
                raise CloudflareError("PUT failed: HTTP 400")
            domains.append({
                "hostname": body["origins"][0]["hostname"],
                "service": WORKER,
            })
            return {}
        if path.startswith("/zones?"):
            wanted = path.split("name=")[1]
            return [ZONE] if wanted == ZONE["name"] else []
        if path == f"/zones/{ZONE['id']}/workers/routes":
            if method == "POST":
                assert body is not None
                routes.append({"pattern": body["pattern"], "script": WORKER})
                return {"pattern": body["pattern"], "script": WORKER}
            return list(routes)
        if path == f"/zones/{ZONE['id']}/dns_records?name=example.com":
            if dns_refuses:
                raise CloudflareError("GET dns_records failed: HTTP 403")
            return list(records)
        raise AssertionError(f"unexpected call: {path}")

    return call


def test_attach_domain_makes_the_hostname_a_custom_domain(credentials, capsys):
    """Cloudflare writes the DNS record and the certificate itself."""
    calls: list = []
    with patch.object(api, "call", side_effect=_domain_api({}, calls)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com"
        )
    assert exit_code == 0
    ((method, path, body),) = [
        entry for entry in calls if "domains/records" in entry[1] and entry[0] == "PUT"
    ]
    assert method == "PUT"
    assert path == f"/accounts/{ACCOUNT}/workers/scripts/{WORKER}/domains/records"
    assert body == {
        "override_scope": True,
        "override_existing_origin": True,
        "override_existing_dns_record": True,
        "origins": [
            {
                "hostname": "example.com",
                "zone_id": ZONE["id"],
                "enabled": True,
                "previews_enabled": False,
            }
        ],
    }
    assert "attached example.com" in capsys.readouterr().out
    # Only a refusal sends the command looking for a record to name.
    assert not [entry for entry in calls if "dns_records" in entry[1]]


def test_attach_domain_names_the_record_to_delete_when_the_api_refuses(
    credentials, capsys
):
    """A refusal that cannot be overridden leaves the record named by hand."""
    state = {
        "attach_refuses": True,
        "records": [{"type": "CNAME", "name": "example.com", "content": "x.pages.dev"}],
    }
    with patch.object(api, "call", side_effect=_domain_api(state)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com"
        )
    assert exit_code == 1
    output = capsys.readouterr().out
    assert "refused to attach" in output
    assert "CNAME example.com -> x.pages.dev" in output
    assert "run this command again" in output


def test_attach_domain_names_the_hostname_when_dns_is_unreadable(credentials, capsys):
    """Without a DNS read, the hint names the hostname whose records block it."""
    state = {"attach_refuses": True, "dns_refuses": True}
    with patch.object(api, "call", side_effect=_domain_api(state)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com"
        )
    assert exit_code == 1
    output = capsys.readouterr().out
    assert "cannot read DNS records" in output
    assert "if example.com holds an A, AAAA or CNAME record" in output
    assert "run this command again" in output


def test_attach_domain_is_idempotent(credentials, capsys):
    state = {"domains": [{"hostname": "example.com", "service": WORKER}]}
    calls: list = []
    with patch.object(api, "call", side_effect=_domain_api(state, calls)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com"
        )
    assert exit_code == 0
    assert not [entry for entry in calls if entry[0] == "PUT"]
    assert "already a custom domain" in capsys.readouterr().out


def test_attach_domain_refuses_to_steal_another_workers_domain(credentials, capsys):
    """A domain another Worker holds is reported, not taken over."""
    state = {"domains": [{"hostname": "example.com", "service": "other-worker"}]}
    with patch.object(api, "call", side_effect=_domain_api(state)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com"
        )
    assert exit_code == 1
    assert "custom domain of worker 'other-worker'" in capsys.readouterr().out


def test_attach_domain_adds_the_routes_of_a_prefixed_site(credentials, capsys):
    """Two routes: the splat pattern, and the bare prefix it misses."""
    calls: list = []
    with patch.object(api, "call", side_effect=_domain_api({}, calls)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com", prefix="app"
        )
    assert exit_code == 0
    created = [entry[2]["pattern"] for entry in calls if entry[0] == "POST"]
    assert created == ["example.com/app/*", "example.com/app"]
    output = capsys.readouterr().out
    assert "added route example.com/app/*" in output
    assert "added route example.com/app" in output


def test_attach_domain_skips_a_route_that_reaches_the_worker(credentials, capsys):
    calls: list = []
    state = {"routes": [{"pattern": "example.com/app/*", "script": WORKER}]}
    with patch.object(api, "call", side_effect=_domain_api(state, calls)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com", prefix="app"
        )
    assert exit_code == 0
    created = [entry[2]["pattern"] for entry in calls if entry[0] == "POST"]
    assert created == ["example.com/app"]
    assert "already reaches" in capsys.readouterr().out


def test_attach_domain_stops_on_a_route_another_worker_holds(credentials, capsys):
    """The route names the Worker that holds it, and nothing else is created."""
    calls: list = []
    state = {"routes": [{"pattern": "example.com/app/*", "script": "router-worker"}]}
    with patch.object(api, "call", side_effect=_domain_api(state, calls)):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com", prefix="app"
        )
    assert exit_code == 1
    assert not [entry for entry in calls if entry[0] == "POST"]
    output = capsys.readouterr().out
    assert "is held by worker 'router-worker'" in output


def test_attach_domain_needs_a_zone_it_can_read(credentials, capsys):
    """A credential that cannot read zones leaves the domain alone."""
    with (
        patch.object(api, "call", side_effect=_domain_api({})),
        patch.object(api, "zone_for", return_value=None),
    ):
        exit_code = run_cloudflare_workers(
            WORKER, WorkersMode.ATTACH_DOMAIN, domain="example.com"
        )
    assert exit_code == 1
    assert "could not read the zone" in capsys.readouterr().out


# ----- Credentials and the account


def test_token_prefers_the_environment(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "from-env")
    assert api_token() == "from-env"


def test_token_falls_back_to_wrangler_login(monkeypatch, tmp_path):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    config = tmp_path / "default.toml"
    config.write_text('oauth_token = "from-wrangler"\n', encoding="UTF-8")
    monkeypatch.setattr(api, "wrangler_config_paths", lambda: (config,))
    assert api_token() == "from-wrangler"


def test_token_refuses_an_expired_wrangler_session(monkeypatch, tmp_path):
    """A stale local login must name itself, not 403 somewhere downstream.

    wrangler refreshes its own token transparently and nothing here does, so
    a session left overnight hands Cloudflare a dead credential. Left to the
    API, that arrives as a bare `403` on whichever call runs first, which
    reads as a scope problem and sends the reader auditing permissions that
    were never wrong.
    """
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    stale = (datetime.now(UTC) - timedelta(hours=15)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    config = tmp_path / "default.toml"
    config.write_text(
        f'oauth_token = "stale"\nexpiration_time = "{stale}"\n', encoding="UTF-8"
    )
    monkeypatch.setattr(api, "wrangler_config_paths", lambda: (config,))
    with pytest.raises(CloudflareError, match="expired on"):
        api_token()


def test_token_accepts_a_live_wrangler_session(monkeypatch, tmp_path):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    fresh = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    config = tmp_path / "default.toml"
    config.write_text(
        f'oauth_token = "live"\nexpiration_time = "{fresh}"\n', encoding="UTF-8"
    )
    monkeypatch.setattr(api, "wrangler_config_paths", lambda: (config,))
    assert api_token() == "live"


def test_token_tolerates_a_session_with_no_recorded_expiry(monkeypatch, tmp_path):
    """An unreadable or absent expiry must not block a working credential."""
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    config = tmp_path / "default.toml"
    config.write_text(
        'oauth_token = "undated"\nexpiration_time = "whenever"\n', encoding="UTF-8"
    )
    monkeypatch.setattr(api, "wrangler_config_paths", lambda: (config,))
    assert api_token() == "undated"


def test_token_absence_names_both_remedies(monkeypatch, tmp_path):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    monkeypatch.setattr(
        api, "wrangler_config_paths", lambda: (tmp_path / "missing.toml",)
    )
    with pytest.raises(CloudflareError, match="wrangler login"):
        api_token()


def test_account_resolves_a_lone_account_from_the_api_token():
    """The ordinary case: one account, so nothing needs configuring.

    A token holding a per-Worker role still enumerates the account it
    belongs to, which is what lets CI carry the token alone.
    """
    with patch.object(api, "call", return_value=[{"id": "solo", "name": "P"}]):
        assert account("token", WORKER) == "solo"


def test_account_reads_the_variable_first(monkeypatch):
    """A token that cannot enumerate accounts settles on the variable."""
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "declared-account")

    def explode(*args, **kwargs):
        raise AssertionError("the variable settles the account without a call")

    with patch.object(api, "call", side_effect=explode):
        assert account("token", WORKER) == "declared-account"


def _multi_account_api(owners):
    """Serve two accounts, letting only *owners* hold the Worker."""

    def call(path, token, method="GET", body=None):
        if path == "/accounts":
            return [
                {"id": "personal", "name": "Personal"},
                {"id": "work", "name": "Work"},
            ]
        if path.endswith(f"/workers/services/{WORKER}"):
            if path.split("/")[2] in owners:
                return {"id": WORKER}
            raise CloudflareError(f"GET {path} failed: HTTP 404")
        raise AssertionError(f"unexpected call: {path}")

    return call


def test_account_picks_the_one_owner_among_several_accounts():
    """A multi-account credential resolves by Worker ownership.

    The Worker name is always known to the caller, so asking which account
    holds it picks the account without a stored identifier.
    """
    with patch.object(api, "call", side_effect=_multi_account_api({"work"})):
        assert account("token", WORKER) == "work"


def test_account_lookup_skips_no_probing_for_a_lone_account():
    """The common path costs one call: no Worker probing when unneeded."""
    calls: list = []

    def call(path, token, method="GET", body=None):
        calls.append(path)
        return SOLO_ACCOUNT

    with patch.object(api, "call", side_effect=call):
        assert account("token", WORKER) == ACCOUNT
    assert calls == ["/accounts"]


def test_account_refuses_when_no_account_is_visible():
    """An empty answer points at a token made under the wrong account."""
    with (
        patch.object(api, "call", return_value=[]),
        pytest.raises(CloudflareError, match="sees no account at all"),
    ):
        account("token", WORKER)


@pytest.mark.parametrize(
    ("owners", "fragment"),
    (
        pytest.param(set(), r"none of them holds a Worker named", id="no-owner"),
        pytest.param({"personal", "work"}, "has no single answer", id="two-owners"),
    ),
)
def test_account_refuses_to_guess_among_several_accounts(owners, fragment):
    """Ownership that has no single answer fails loudly rather than guessing.

    Deploying into a guessed account is worse than not deploying, and the
    remedy for both shapes is the same: a token created under the account
    the Worker belongs to, or the `CLOUDFLARE_ACCOUNT_ID` variable.
    """
    with (
        patch.object(api, "call", side_effect=_multi_account_api(owners)),
        pytest.raises(CloudflareError, match=fragment),
    ):
        account("token", WORKER)


@pytest.mark.parametrize(
    "days_away",
    (
        pytest.param(5, id="five-days-out"),
        pytest.param(200, id="far-away"),
    ),
)
def test_token_expiry_warning_counts_down(days_away):
    """Cloudflare never warns about expiry, so the deploy has to."""
    expires = (datetime.now(UTC) + timedelta(days=days_away, hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )

    def call(path, token, method="GET", body=None):
        if path == "/accounts/orchard/tokens/verify":
            # The account endpoint rejects a user-owned token, and the
            # fallback must absorb that rather than fail the run.
            raise CloudflareError("HTTP 401")
        return {"id": "token-id", "expires_on": expires}

    with patch.object(api, "call", side_effect=call):
        warning = token_expiry_warning("token", "orchard")
    if days_away == 5:
        assert warning is not None
        assert "Rotate now" in warning
    else:
        assert warning is None


def test_token_expiry_warning_counts_the_hours_of_a_last_day():
    """A token dying today is hours away: whole days would floor that to zero."""
    # A minute of slack: the hour count is truncated, so a bare 5 hours renders
    # as 4 by the time the warning is built.
    expires = (datetime.now(UTC) + timedelta(hours=5, minutes=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )

    def call(path, token, method="GET", body=None):
        return {"id": "token-id", "expires_on": expires}

    with patch.object(api, "call", side_effect=call):
        warning = token_expiry_warning("token", "orchard")
    assert warning is not None
    assert "expires" in warning
    assert "in 5 hours" in warning


def test_token_expiry_warning_names_an_unreadable_expiry():
    """A credential that verifies nowhere gets a warning, never an error."""

    def call(path, token, method="GET", body=None):
        if path == "/accounts/orchard/tokens/verify":
            raise CloudflareHTTPError(f"GET {path} failed: HTTP 403", 403)
        raise CloudflareError(f"GET {path} failed: timed out")

    with patch.object(api, "call", side_effect=call):
        warning = token_expiry_warning("token", "orchard")
    assert warning is not None
    assert warning.startswith(
        "cannot read the API token's expiry (account endpoint: HTTP 403,"
        " user endpoint: no usable answer)"
    )


# ----- The transport


def _http_error(code: int, body: bytes) -> HTTPError:
    """An `HTTPError` carrying *body*, as `urlopen` raises it."""
    return HTTPError(
        "https://api.example.test", code, "Error", Message(), BytesIO(body)
    )


def _envelope(**fields: object) -> FakeResponse:
    """An answer of the REST API, wrapped the way Cloudflare wraps them all."""
    return FakeResponse(json.dumps(fields).encode())


def test_call_returns_the_result_of_the_envelope():
    answer = _envelope(success=True, result=[{"id": "orchard"}])
    with patch("repomatic.http.urlopen", return_value=answer) as mock_open:
        assert api.call("/accounts", "token-under-test") == [{"id": "orchard"}]
    sent = mock_open.call_args.args[0]
    assert sent.get_header("Authorization") == "Bearer token-under-test"
    assert sent.get_header("User-agent").startswith("repomatic/")


def test_call_sends_a_write_as_json():
    with patch(
        "repomatic.http.urlopen", return_value=_envelope(success=True, result={})
    ) as mock_open:
        api.call("/zones", "token", method="POST", body={"name": "example.com"})
    sent = mock_open.call_args.args[0]
    assert sent.get_method() == "POST"
    assert json.loads(sent.data) == {"name": "example.com"}
    assert sent.get_header("Content-type") == "application/json"


@pytest.mark.parametrize(
    "failure",
    (
        pytest.param(TimeoutError("timed out"), id="timeout"),
        pytest.param(ConnectionResetError("reset by peer"), id="reset"),
        pytest.param(RemoteDisconnected("Remote end closed connection"), id="dropped"),
    ),
)
def test_call_turns_a_broken_connection_into_a_cloudflare_error(failure):
    """A stalled or dropped connection reaches the command as a caught error.

    It never surfaces as a traceback.
    """
    with (
        patch("repomatic.http.urlopen", side_effect=failure),
        pytest.raises(CloudflareError, match="GET /accounts failed") as excinfo,
    ):
        api.call("/accounts", "token")
    assert not isinstance(excinfo.value, CloudflareHTTPError)


def test_call_keeps_the_status_and_body_of_a_refusal():
    refused = _http_error(404, b'{"errors": [{"code": 8000007}]}')
    with (
        patch("repomatic.http.urlopen", side_effect=refused),
        pytest.raises(CloudflareHTTPError, match="HTTP 404") as excinfo,
    ):
        api.call("/accounts/orchard/workers/services/papaya", "token")
    assert excinfo.value.status == 404
    assert "8000007" in str(excinfo.value)


def test_call_names_the_likely_cause_of_a_403_on_accounts():
    with (
        patch("repomatic.http.urlopen", side_effect=_http_error(403, b"")),
        pytest.raises(CloudflareHTTPError, match="CLOUDFLARE_ACCOUNT_ID"),
    ):
        api.call("/accounts", "token")


@pytest.mark.parametrize(
    ("answer", "fragment"),
    (
        pytest.param(
            _envelope(success=False, errors=[{"code": 7003}]),
            "returned errors",
            id="errors",
        ),
        pytest.param(FakeResponse(b"<html>"), "not JSON", id="not-json"),
    ),
)
def test_call_refuses_an_answer_it_cannot_use(answer, fragment):
    with (
        patch("repomatic.http.urlopen", return_value=answer),
        pytest.raises(CloudflareError, match=fragment),
    ):
        api.call("/accounts", "token")


@pytest.mark.parametrize(
    ("label", "expected"),
    (
        (Status.OK, "ok    fig\n"),
        (Status.DRIFT, "DRIFT fig\n"),
        (None, "      fig\n"),
    ),
)
def test_print_status_aligns_every_message(capsys, label, expected):
    print_status(label, "fig")
    assert capsys.readouterr().out == expected


# ----- Credentials and the Worker


@pytest.mark.parametrize(
    ("macos", "expected"),
    (
        pytest.param(True, ("home/Library/Preferences", "xdg"), id="macos"),
        pytest.param(False, ("xdg",), id="elsewhere"),
    ),
)
def test_wrangler_config_paths_resolve_when_called(
    monkeypatch, tmp_path, macos, expected
):
    """The paths follow the home and XDG directories of the moment.

    Read at import, they would keep whatever the process saw then, and a
    caller that moves either directory would probe stale paths.
    """
    # `~` expands against HOME on POSIX and USERPROFILE on Windows.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(api, "is_macos", lambda: macos)
    assert wrangler_config_paths() == tuple(
        tmp_path / parent / WRANGLER_CONFIG_FILE for parent in expected
    )


def test_wrangler_config_paths_default_to_the_xdg_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(api, "is_macos", lambda: False)
    assert wrangler_config_paths() == (tmp_path / ".config" / WRANGLER_CONFIG_FILE,)


@pytest.mark.parametrize(
    ("given", "declared", "expected"),
    (
        ("papaya-site", "kiwi-site", "papaya-site"),
        (None, "kiwi-site", "kiwi-site"),
    ),
)
def test_resolve_worker_prefers_the_named_worker(given, declared, expected):
    publish_config(Config(site_cloudflare_worker=declared))
    assert resolve_worker(given) == expected


def test_resolve_worker_falls_back_to_the_repository_name(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "orchard/papaya")
    publish_config(Config())
    assert resolve_worker() == "papaya"


# ----- The path prefix


REDIRECTS = (
    "# Pages that moved.\n"
    "/old /new 301\n"
    "lemon /citrus/lemon/  # The engine adds the leading slash.\n"
    "/blog/* /posts/:splat 301\n"
    "/:fruit/recipes /:fruit/dishes\n"
    "/market https://market.example.com/ 302\n"
    "/basket/* /fruit-list 200\n"
    "\n"
    "https://example.com/kiwi /kiwi 301\n"
    "/lonely\n"
)
"""A `_redirects` file with each kind of line the engine reads."""

SITE = {
    "404.html": "<p>No fig here.</p>",
    "_headers": "/*\n  X-Content-Type-Options: nosniff\n",
    "_redirects": "/old /new 301\n",
    "_static/style.css": "p {}",
    # A folder named like the prefix moves under it with the rest.
    "app/index.html": "<p>Apricot.</p>",
    "index.html": "<p>Kiwi.</p>",
}
"""A built site, each file by its path, with both rule files."""


def _build(root, files):
    """Write *files*, a mapping of paths to contents, under *root*.

    Give *root* a folder of its own: `tmp_path` also holds the `app-dir` of
    the fixture that isolates the user configuration, which would join the site.
    """
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="UTF-8")
    return root


def _tree(root):
    """Every file under *root*, by its path, with its content."""
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="UTF-8")
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_prefix_redirects_moves_every_path_of_the_site():
    assert prefix_redirects(REDIRECTS, "app") == (
        "# Pages that moved.\n"
        "/app/old /app/new 301\n"
        "/app/lemon /app/citrus/lemon/\n"
        "/app/blog/* /app/posts/:splat 301\n"
        "/app/:fruit/recipes /app/:fruit/dishes\n"
        "/app/market https://market.example.com/ 302\n"
        "/app/basket/* /app/fruit-list 200\n"
        "\n"
        # The engine reads no rule on either line, so neither changes.
        "https://example.com/kiwi /kiwi 301\n"
        "/lonely\n"
    )


def test_prefix_redirects_keeps_every_rule_the_engine_reads():
    """The engine keeps, drops and counts the same rules, under the prefix.

    Past 100 pattern rules, the engine stops reading the file. The prefix
    leaves that line where it was, and a duplicate source stays a duplicate.
    """
    patterns = "\n".join(f"/fig-{index}/* /plum/:splat" for index in range(101))
    text = f"{REDIRECTS}/old /elsewhere\n{patterns}\n"
    before = parse_redirects(text)
    after = parse_redirects(prefix_redirects(text, "docs/v2"))
    assert before.aborted_at_line is not None
    assert after.aborted_at_line == before.aborted_at_line
    assert len(after.invalid) == len(before.invalid)
    assert [(rule.source, rule.destination, rule.status) for rule in after.rules] == [
        (
            f"/docs/v2{rule.source}",
            f"/docs/v2{rule.destination}"
            if rule.destination.startswith("/")
            else rule.destination,
            rule.status,
        )
        for rule in before.rules
    ]


def test_prefix_headers_moves_the_path_of_every_rule():
    text = (
        "# Every page.\n"
        "/*\n"
        "  X-Content-Type-Options: nosniff\n"
        "/downloads/*\n"
        "  ! Cache-Control\n"
        "https://:project.workers.dev/*\n"
        "  X-Robots-Tag: noindex\n"
    )
    assert prefix_headers(text, "app") == (
        "# Every page.\n"
        "/app/*\n"
        "  X-Content-Type-Options: nosniff\n"
        "/app/downloads/*\n"
        "  ! Cache-Control\n"
        "https://:project.workers.dev/app/*\n"
        "  X-Robots-Tag: noindex\n"
    )


def test_nest_moves_the_site_under_the_prefix(tmp_path):
    root = _build(tmp_path / "site", SITE)
    assert nest(root, "app") == ("_headers", "_redirects")
    assert _tree(root) == {
        "_headers": "/app/*\n  X-Content-Type-Options: nosniff\n",
        "_redirects": "/app/old /app/new 301\n",
        "app/404.html": "<p>No fig here.</p>",
        "app/_static/style.css": "p {}",
        "app/app/index.html": "<p>Apricot.</p>",
        "app/index.html": "<p>Kiwi.</p>",
    }
    assert sorted(entry.name for entry in root.iterdir()) == [
        "_headers",
        "_redirects",
        "app",
    ]


def test_nest_makes_each_folder_of_a_deeper_prefix(tmp_path):
    root = _build(tmp_path / "site", {"index.html": "<p>Kiwi.</p>"})
    assert nest(root, "docs/v2") == ()
    assert _tree(root) == {"docs/v2/index.html": "<p>Kiwi.</p>"}


def test_nest_moves_a_file_named_like_the_prefix(tmp_path):
    """Only a folder of that name can be the prefix of a nested site."""
    root = _build(tmp_path / "site", {"app": "Apricot."})
    assert nest(root, "app") == ()
    assert _tree(root) == {"app/app": "Apricot."}


def test_nest_twice_changes_nothing(tmp_path, capsys):
    root = _build(tmp_path / "site", SITE)
    run_nest(root, "app")
    nested = _tree(root)
    assert nest(root, "app") is None
    run_nest(root, "app")
    assert _tree(root) == nested
    assert "already serves the site under /app/" in capsys.readouterr().out


def test_prefixes_leave_a_line_the_engine_skips_as_written():
    """The engine ignores a line over its length limit, so no rule moves there."""
    line = "/" + "a" * MAX_LINE_LENGTH
    assert prefix_headers(line, "app") == line
    assert prefix_redirects(f"{line} /b", "app") == f"{line} /b"


def test_nest_refuses_a_rule_the_prefix_pushes_over_the_line_limit(tmp_path):
    """The engine ignores a longer line, so the rule on it would stop working."""
    source = "/" + "a" * (MAX_LINE_LENGTH - 4)
    root = _build(
        tmp_path / "site",
        {"_redirects": f"/kiwi /fig\n{source} /b\n", "index.html": "<p>Kiwi.</p>"},
    )
    before = _tree(root)
    with pytest.raises(ValueError, match=r"line\(s\) 2 of \S+_redirects would be over"):
        nest(root, "app")
    assert _tree(root) == before


def test_run_nest_leaves_the_site_alone_without_a_prefix(tmp_path, capsys):
    root = _build(tmp_path / "site", SITE)
    run_nest(root, "")
    assert _tree(root) == SITE
    assert "no site.path-prefix declared" in capsys.readouterr().out


# ----- The command line


@pytest.mark.parametrize(
    "args",
    (
        pytest.param([], id="none"),
        pytest.param(["--create", "--attach-domain", "example.com"], id="two"),
    ),
)
def test_cli_wants_exactly_one_mode(args):
    result = CliRunner().invoke(repomatic, ["cloudflare-workers", *args])
    assert result.exit_code == 2
    assert (
        "Pick exactly one of --attach-domain, --create, --deploy, --nest."
        in result.output
    )


def test_cli_refuses_a_dry_run_of_another_mode():
    result = CliRunner().invoke(
        repomatic, ["cloudflare-workers", "--create", "--dry-run"]
    )
    assert result.exit_code == 2
    assert "--dry-run belongs to --deploy" in result.output


@pytest.fixture
def prefixed_project(tmp_path, monkeypatch):
    """A checkout that serves its Cloudflare Workers site under `/app/`."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "papaya"\n\n[tool.repomatic]\n'
        'site.deploy = "cloudflare-workers"\nsite.path-prefix = "app"\n',
        encoding="UTF-8",
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_cli_nest_reads_the_prefix_and_no_worker(prefixed_project, monkeypatch):
    """The nest works on files alone: it needs no Worker and no credential."""
    monkeypatch.setattr("repomatic.cli.site.resolve_worker", lambda worker: "")
    site = _build(prefixed_project / "site", SITE)
    result = CliRunner().invoke(repomatic, ["cloudflare-workers", "--nest", str(site)])
    assert result.exit_code == 0, result.output
    assert "moved the site in" in result.output
    assert (site / "app" / "index.html").is_file()
    redirects = (site / "_redirects").read_text(encoding="UTF-8")
    assert redirects == "/app/old /app/new 301\n"


def test_cli_nest_reports_a_refusal_without_a_traceback(prefixed_project):
    source = "/" + "a" * (MAX_LINE_LENGTH - 4)
    site = _build(prefixed_project / "site", {"_redirects": f"{source} /b\n"})
    result = CliRunner().invoke(repomatic, ["cloudflare-workers", "--nest", str(site)])
    assert result.exit_code == 1
    assert "Nothing moved." in result.output
    assert "Traceback" not in result.output


def test_cli_needs_a_worker_name(monkeypatch):
    monkeypatch.setattr("repomatic.cli.site.resolve_worker", lambda worker: "")
    result = CliRunner().invoke(repomatic, ["cloudflare-workers", "--create"])
    assert result.exit_code == 2
    assert "No Worker name: pass --worker" in result.output


def test_cli_passes_the_mode_and_the_worker(monkeypatch):
    seen: dict = {}

    def run(worker, mode, **kwargs):
        seen.update(worker=worker, mode=mode, **kwargs)
        return 0

    monkeypatch.setattr("repomatic.cli.site.run_cloudflare_workers", run)
    result = CliRunner().invoke(
        repomatic,
        [
            "cloudflare-workers",
            "--attach-domain",
            "example.com",
            "--worker",
            "fig",
        ],
    )
    assert result.exit_code == 0, result.output
    assert seen["worker"] == "fig"
    assert seen["mode"] is WorkersMode.ATTACH_DOMAIN
    assert seen["domain"] == "example.com"


def test_cli_reports_a_cloudflare_error_without_a_traceback(monkeypatch):
    def refuse(worker, mode, **kwargs):
        msg = "GET /accounts failed: timed out"
        raise CloudflareError(msg)

    monkeypatch.setattr("repomatic.cli.site.run_cloudflare_workers", refuse)
    result = CliRunner().invoke(
        repomatic, ["cloudflare-workers", "--create", "--worker", "fig"]
    )
    assert result.exit_code == 1
    assert "GET /accounts failed: timed out" in result.output
    assert "Traceback" not in result.output
