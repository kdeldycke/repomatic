# Move the Cloudflare site lane from Pages to Workers

Implementation plan for `repomatic` `9.0.0`. A later session implements it from this file alone. Tick each box as its step is done, and delete this file in the commit that ticks the last one.

Paths are relative to `/Users/kde/code/repomatic/` unless they name another repository under `/Users/kde/code/`. The Cloudflare facts below were checked against Cloudflare's documentation on 2026-12-07: re-read a source before you rely on a fact it backs.

## Goal and constraints

- Replace the `cloudflare-pages` site lane with a `cloudflare-workers` lane in `9.0.0`.
- Make a clean break: no alias, no deprecation period, no migration code in repomatic. Remove every part the Workers lane does not need.
- A site can be down for a couple of hours during its move. These are low-traffic documentation sites, so the plan has no zero-downtime steps and no rollback window.
- URLs must keep working after the move: legacy `github.io` links, `.html` links and `_redirects` rules.

## Facts the design depends on

01. Cloudflare sends new projects to Workers and adds new features to Workers only. Pages keeps working, and Cloudflare has announced no end date for it.
02. A token can hold a Workers role on one Worker: Editor at the *Individual Workers* scope. Three limits apply:
    - Per-Worker roles apply only to Workers that already exist. Creating a Worker needs the product-level Admin role.
    - Custom Domains do not support per-Worker roles yet ("Support is planned").
    - A change to a route or a Custom Domain also needs *Zone → Workers Routes → Write* on each zone. Once the connection exists, Editor alone can deploy new versions.
03. In September 2026, a per-Worker Editor token failed `wrangler deploy` with error `10000` on a metadata read of `/accounts/{id}/workers/services/{name}`, and Cloudflare staff said they fixed it. If the token fails, retry once before you change its scope.
04. A Custom Domain needs the zone on Cloudflare. All four zones are: `repomatic.net`, `inframac.run`, `mpm.run` and `deldycke.com` answer `elma.ns.cloudflare.com` and `logan.ns.cloudflare.com` (`dig NS`, run with the sandbox off because the sandbox blocks socket binds).
05. Cloudflare creates the DNS record and the certificate of a Custom Domain itself. It refuses to create one on a hostname that has a `CNAME`, like the proxied `CNAME` to `{project}.pages.dev` that the Pages setup created. The migration guide says Wrangler can overwrite that record.
06. A Worker on a Custom Domain acts as an origin, and Workers on routes run before it. So a route like `mpm.run/app/*` on one Worker answers before the Custom Domain Worker of `mpm.run`.
07. Static assets keys: `assets.directory`, `assets.not_found_handling` and `assets.html_handling`.
    - `not_found_handling` has no default page. Set it to `404-page` to serve the nearest `404.html` up the tree, like Pages did.
    - `html_handling` defaults to `auto-trailing-slash`. `/page.html` gets a 307 to `/page` (Pages sent a 308), and `/dir` gets a 307 to `/dir/`.
08. `_redirects` and `_headers` work on Workers static assets, at the root of the assets directory. They do not apply to requests that Worker code serves, and an assets-only Worker runs no code. The `workers-shared` constants still give 2000 static rules, 100 dynamic rules, 2000-character lines and 100 header rules, so `repomatic/cloudflare/redirects.py` stays valid. Cloudflare's redirects page says 1,000 characters per line, which disagrees with that code.
09. The limits are 25 MiB per file, and 20,000 files per version (Free) or 100,000 (Paid). The R2 offload stays.
10. `wrangler deploy` requires `compatibility_date`. It takes `--config`, `--dry-run` and `--message`.
11. In a Claude Code session, wrangler `4.168.0` runs `pages project create` through its Workers autoconfig, which fails. When a wrangler command fails in a session, run it from your terminal.

## Sites to move

| Site                 | Repository             | Pages project          | Worker                 | Specifics                                                                                                                                                                                                                                   |
| :------------------- | :--------------------- | :--------------------- | :--------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `repomatic.net`      | `repomatic`            | `repomatic`            | `repomatic`            | Sphinx `html`. Ships `docs/_redirects` and `docs/404.html`.                                                                                                                                                                                 |
| `inframac.run`       | `inframac`             | `inframac`             | `inframac`             | Sphinx. `inframatic.run` and `inframac.app` redirect to it with a Redirect Rule.                                                                                                                                                            |
| `mpm.run`            | `meta-package-manager` | `meta-package-manager` | `meta-package-manager` | Sphinx `dirhtml`. `docs/infrastructure.md` documents the Pages setup.                                                                                                                                                                       |
| `mpm.run/app/`       | `mpm-app`              | `mpm-app`              | `mpm-app`              | Sphinx `dirhtml`. The `mpm-app-router` Worker (`cloudflare/app-router.js`, routes `mpm.run/app/*` and `mpm.run/app`) strips `/app` and fetches `mpm-app.pages.dev`.                                                                         |
| `kevin.deldycke.com` | `blog`                 | `kevin-deldycke-blog`  | `kevin-deldycke-blog`  | Pelican. Its own `.github/workflows/deploy.yaml` runs `pages deploy`, with a `CLOUDFLARE_ACCOUNT_ID` secret. Committed `wrangler.toml`. R2 bucket `blog-files` on `files.deldycke.com`. Sets `site.cloudflare-*` keys that `9.0.0` removes. |

## Target design

### Configuration

| `8.x`                                     | `9.0.0`                                                                                    |
| :---------------------------------------- | :----------------------------------------------------------------------------------------- |
| `site.deploy = "cloudflare-pages"`        | `site.deploy = "cloudflare-workers"`                                                       |
| `site.cloudflare-project`                 | `site.cloudflare-worker`, default: the repository name                                     |
| `site.cloudflare-compatibility-date`      | Removed. repomatic pins one date in a named constant of `repomatic/cloudflare/workers.py`. |
| `site.cloudflare-placement`               | Removed. An assets-only Worker runs no code to place.                                      |
| `site.cloudflare-r2-bucket`, `-r2-domain` | Unchanged.                                                                                 |
| `site.path-prefix`                        | Unchanged key. A route on the site's Worker serves the folder.                             |
| Metadata key `cloudflare_project`         | `cloudflare_worker`                                                                        |

A config that still says `cloudflare-pages` fails with the existing `Unsupported site.deploy` error. Add no special case for it.

### Commands

`repomatic cloudflare-workers` replaces `repomatic cloudflare-pages`, with these modes:

- `--create`: when the Worker does not exist, deploy a one-page placeholder tree through the generated config. Creating a Worker needs product-level rights, so run it from a `wrangler login` session. With `workers_dev = false`, nobody can reach the placeholder.
- `--deploy DIRECTORY [--dry-run]`: resolve the account, then write the generated config to a temporary file. Run `wrangler deploy --config {file} --message {commit SHA of the checkout}` through `repomatic.tooling.runner.run_tool()`. When the token expires within 30 days, emit a warning annotation with `repomatic.github.outputs.emit_annotation()`. `--dry-run` skips the account lookup and the token check, so it runs with no credential. **Measured 2026-12-08:** wrangler still authenticates on a dry run, and in a non-interactive environment with a lapsed `wrangler login` session it demands `CLOUDFLARE_API_TOKEN`, so the dry run needs a live credential even though repomatic resolves none.
- `--attach-domain DOMAIN`: without `site.path-prefix`, make `DOMAIN` a Custom Domain of the Worker, replacing a record that blocks it if the API allows. With a prefix, add the routes `{DOMAIN}/{prefix}/*` and `{DOMAIN}/{prefix}` instead. Skip a route that exists already, and stop with a message naming the Worker that holds a route under another name. Run it from a `wrangler login` session, which has the zone rights.
- `--nest DIRECTORY`: unchanged.

Remove `--apply`, `--check` and `--dump`. `repomatic cloudflare-r2` keeps its modes, and its `--project` option becomes `--worker`.

The generated config:

```json
{
  "name": "{worker}",
  "account_id": "{resolved account}",
  "compatibility_date": "{pinned constant}",
  "assets": {
    "directory": "{absolute path of DIRECTORY}",
    "html_handling": "auto-trailing-slash",
    "not_found_handling": "404-page"
  },
  "workers_dev": false,
  "preview_urls": false,
  "send_metrics": false
}
```

It declares no `routes`: the CI token cannot change them, and `--attach-domain` sets them once. No repository commits a Wrangler config any more.

### Credentials

- CI: `CLOUDFLARE_API_TOKEN` is an account-owned token with *Workers → Editor* on the site's Worker alone (scope *Individual Workers*) and a one-year TTL. Name it with the token-name helper of `repomatic/setup_guide.py`.
- If the token still fails `wrangler deploy` after one retry, use the account-wide *Workers Scripts → Edit* instead. It reaches no more than today's *Cloudflare Pages → Edit*.
- If the token cannot list its account through `GET /accounts`, add a repository variable `CLOUDFLARE_ACCOUNT_ID`, which `api.account()` reads first. The account ID is not a credential, so a variable fits.
- Local: a `wrangler login` session for `--create`, `--attach-domain` and `cloudflare-r2 --create`.
- The R2 key pair does not change.

### Workflow

- `deploy-docs-cloudflare` in `.github/workflows/docs.yaml` gates on `site_deploy == 'cloudflare-workers'`. Its steps are the build, `--nest`, the R2 offload, then `repomatic cloudflare-workers --deploy ./docs/_build`, and the failure on dropped files. Its display name becomes "Deploy Sphinx doc to Cloudflare Workers". The job ID stays, so downstream callers do not change.
- Remove the `cloudflare-config-drift` job. The monthly scheduled deploy turns a lapsed token red, and `--deploy` warns a month before expiry.

### Lint checks and setup guide

- `cloudflare-pages-secrets` becomes `cloudflare-secrets`, and `pages-redirects` becomes `cloudflare-redirects`. The check IDs are not configurable, so the renames break nothing.
- Remove `wrangler-toml`, `check_wrangler_config()` and `WRANGLER_TOML`, since no repository commits a Wrangler config any more.
- `pages-deployment-source` and `pages-redirect-preserved` stay: they check GitHub Pages.
- `oversized-site-files` keeps its logic. Change its wording.
- The setup guide step becomes `step_cloudflare_workers`, from a rewritten template.

## Implementation

### 1. Version

- [x] Merge the draft pull request on the `major-version-increment` branch, which the `bump-version` job keeps open. It moves `8.7.0.dev0` to `9.0.0.dev0`.

### 2. Code

- [x] Create `repomatic/cloudflare/workers.py` from `repomatic/cloudflare/pages.py`, and delete `pages.py`:
  - Keep `nest()`, `run_nest()`, `prefix_redirects()`, `prefix_headers()` and `RULE_FILES` unchanged. Edit their docstrings: the route forwards the path unchanged, and nothing strips the prefix.
  - Delete `Setting`, `desired_settings()`, `_diff()`, `_patch_body()`, `_lookup()`, `_is_unset()`, `_redact()`, `_create_if_missing()`, `_ensure_dns_record()`, `MISSING`, `SECRET_KEYS` and the Pages version of `_attach_domain()`. Cloudflare creates the DNS record of a Custom Domain itself.
  - Add `WorkersMode` (`create`, `deploy`, `attach-domain`, `nest`), the pinned compatibility date constant, `wrangler_config()` as a pure function, and the runner of each mode.
  - Reuse `api.zone_for()`, `print_status()` and `Status`.
- [x] `repomatic/cloudflare/api.py`:
  - `account()` reads `CLOUDFLARE_ACCOUNT_ID` first. With several accounts, it asks a Workers endpoint which account holds the Worker.
  - `resolve_project()` becomes `resolve_worker()`.
  - Rewrite the `403` hint of `call()` and the docstrings that name *Cloudflare Pages: Edit*.
  - Keep `api_token()`, `wrangler_config_paths()`, `token_expiry_warning()` and `zone_for()`.
- [x] `repomatic/cloudflare/r2.py`:
  - Rename `PAGES_MAX_FILE_SIZE` and `PAGES_LIMIT_LABEL` to asset-limit names.
  - Rename each `project` parameter to `worker`.
  - Make each message and the summary heading name the static assets limit.
  - Rewrite the note on old deployments: `wrangler rollback` can bring an old version back, so the bucket is still never pruned.
- [x] `repomatic/cloudflare/redirects.py`: in the docstrings, the engine serves Workers static assets. Keep the `workers-sdk` source links.
- [x] `repomatic/config.py`:
  - `SITE_DEPLOY_TARGETS` holds `cloudflare-workers` and `github-pages`.
  - Rename the field `site_cloudflare_project` to `site_cloudflare_worker`, and check it against Cloudflare's Worker name rules (read the current rule first).
  - `Config.cloudflare_project()` becomes `cloudflare_worker()`.
  - Delete `site_cloudflare_compatibility_date`, `site_cloudflare_placement` and `CLOUDFLARE_PLACEMENT_MODES`, with their checks in `__post_init__`.
  - Rewrite the `site.deploy` and `site.path-prefix` docstrings for Workers.
  - In the bundled `.gitignore` content, keep `.wrangler/`, since local wrangler commands still write it.
- [x] `repomatic/metadata/core.py`: rename the `cloudflare_project` key and property to `cloudflare_worker`.
- [x] `repomatic/cli/site.py` and `repomatic/cli/main.py`: rename the command and its `LazySubcommand`, set the new modes, replace `--project` with `--worker` on both commands, and update the help examples.
- [x] `repomatic/lint_repo/roster.py`, `site.py` and `context.py`: apply the lint checks of the target design, with each predicate on `deploys_to("cloudflare-workers")`.
- [x] `repomatic/setup_guide.py`: change the step placeholder, title, template and predicate.
- [x] `repomatic/templates/setup-guide-cloudflare-pages.md` becomes `setup-guide-cloudflare-workers.md`. It keeps the warning that GitHub Pages must stay enabled, and gets three steps:
  1. Create the Worker with `repomatic cloudflare-workers --create`.
  2. Mint the per-Worker token. Use the form fields recorded in step 5, and prefill the token form URL where it can carry them.
  3. Store the token with `gh secret set CLOUDFLARE_API_TOKEN --repo $repo_slug`.
- [x] `repomatic/tooling/registry.py`: change the `wrangler` `docs_notes` example to `deploy --config`, and its text to the Workers lane.
- [x] `.github/workflows/docs.yaml`: apply the workflow design, and rewrite the comments that name Pages, Direct Upload or `wrangler pages deploy`.
- [x] `pyproject.toml`: set `site.deploy = "cloudflare-workers"`. Rewrite the "Migration in progress" comment above it, which is out of date: the Pages project and its token exist, and both Cloudflare jobs passed on 2026-12-07.

### 3. Tests

- [x] `tests/test_cloudflare.py`: test `wrangler_config()`, each mode with the API and `run_tool()` mocked, and `nest()` as before.
- [x] Update `tests/test_cloudflare_r2.py`, `tests/test_config.py`, `tests/test_metadata.py`, `tests/test_lint_repo.py`, `tests/test_setup_guide.py`, `tests/test_workflows.py`, `tests/test_templating.py` and `tests/cli-test-suite.toml`.
- [x] Rename `tests/test_pages_redirects.py` to `tests/test_redirects.py`, and make its docstring name the Workers engine.
- [x] Before you commit, find what is left: `command rg -n -i 'cloudflare-pages|cloudflare_pages|cloudflare_project|cloudflare-project|PAGES_|pages\.dev|pages deploy|placement' --glob '!changelog.md' --glob '!docs/changelog-archive.md' --glob '!docs/_build/**'`

### 4. Docs and changelog

- [x] Rewrite `docs/cloudflare.md` as "Cloudflare Workers". Keep the page path and these anchors, which lint messages, the setup guide and downstream comments link: `#files-over-25-mib`, `#leaving-github-pages-behind-urls-intact` and `#the-redirects-engine-as-it-actually-is`.
  - Keep, with Workers wording: *Files over 25 MiB*, *Serving the site under a path prefix* (rewritten around the route), *The redirects engine, as it actually is*, *Leaving GitHub Pages behind, URLs intact* (the last hop is now a 307), *Headers and content types*, and *Reading the audit log*.
  - Replace: *From a domain name to a published site*, *The URL shape changes underneath you*, *The token* and *Rotating the token*.
  - Remove: *Direct Upload, and why nothing else*, *The token cannot be scoped to one project*, *The drift check* and *The pages.dev hostname*.
  - Add *Moving a site from Cloudflare Pages*: the runbook of step 7, and what step 5 measured.
- [x] Update `docs/configuration.md`, `docs/workflows.md`, the Pages comments in `docs/conf.py`, and the `docs/upstream-development.md` sync list if it names a removed item.
- [x] Run `repomatic update-docs` to regenerate the API stubs. Delete `docs/repomatic.cloudflare.pages.md` and any other stub it leaves stale.
- [x] `changelog.md`: Breaking bullets first, then the bullet edits.
  - **Breaking:** Replace the `cloudflare-pages` site target with `cloudflare-workers`, which deploys the built site as a Worker with static assets. Move each site with the migration steps of the Cloudflare page.
  - **Breaking:** Rename `repomatic cloudflare-pages` to `repomatic cloudflare-workers`, which adds `--deploy` and drops `--apply`, `--check` and `--dump`.
  - **Breaking:** Rename `site.cloudflare-project` to `site.cloudflare-worker`, the `cloudflare_project` metadata key to `cloudflare_worker`, and `cloudflare-r2 --project` to `--worker`.
  - **Breaking:** Remove `site.cloudflare-compatibility-date`, `site.cloudflare-placement`, the `cloudflare-config-drift` job and the `wrangler-toml` check of `lint-repo`.
  - **Breaking:** The deploy token needs the Workers Editor role on the site's Worker, in place of *Cloudflare Pages → Edit*.
  - Rewrite the unreleased `site.path-prefix` bullet: the folder is served through a route on the site's Worker.

### 5. Move `repomatic.net` before the release

This move also checks the facts that the code depends on. Run the CLI from the checkout with `uv run repomatic …`.

1. [ ] Run `wrangler login`, then `uv run repomatic cloudflare-workers --create`. If Cloudflare refuses the name while the Pages project holds it, delete the Pages project first.
2. [ ] Mint the per-Worker token. Record the form fields for the setup guide template. Store it: `gh secret set CLOUDFLARE_API_TOKEN --repo kdeldycke/repomatic`.
3. [ ] Push the code to `main` and follow the runs with `repomatic ci-status --wait`. The Docs run deploys the Worker.
4. [ ] Delete the Pages project with `wrangler pages project delete repomatic`. From then on, `repomatic.net` is down.
5. [ ] Run `uv run repomatic cloudflare-workers --attach-domain repomatic.net`. If the leftover `CNAME` to `repomatic.pages.dev` blocks it, delete that record and run the command again.
6. [ ] Check these facts, record each answer in `docs/cloudflare.md`, and fix the code where a fact differs from this plan:
   - [ ] The per-Worker token passes `wrangler deploy`, `GET /accounts` and `GET /accounts/{id}/tokens/verify`. If `GET /accounts` fails, add the `CLOUDFLARE_ACCOUNT_ID` variable.
   - [ ] A later CI deploy keeps the Custom Domain, although the config declares no routes.
   - [ ] `/install.html` gets a 307 to `/install`, `/install` serves the page, and a missing path serves `404.html` with status 404.
   - [ ] Each `docs/_redirects` rule answers with its status and `Location`.
   - [ ] Every response carries `X-Content-Type-Options: nosniff`. If none does, add the rule to `_headers`.
   - [ ] `/_redirects` and `/_headers` are not served as files. If they are, `--deploy` writes an `.assetsignore` that lists them.
   - [ ] A legacy `https://kdeldycke.github.io/repomatic/install.html` link ends on `https://repomatic.net/install`.
   - [ ] The Custom Domain API can replace the `CNAME` that blocks it. If not, `--attach-domain` prints the record to delete, as the Pages version did.
7. [ ] Revoke the old *Cloudflare Pages → Edit* token.

### 6. Release

- [ ] Release `9.0.0` through the usual release pull request.

### 7. Move the other sites

The runbook for each site, run from its checkout once the `sync-repomatic` pull request to `9.0.0` is open. The CLI comes from `uvx 'repomatic==9.0.0'`.

1. [ ] Edit the upgrade pull request: set `site.deploy = "cloudflare-workers"`, rename `site.cloudflare-project` to `site.cloudflare-worker`, and delete `site.cloudflare-compatibility-date` and `site.cloudflare-placement`.
2. [ ] Run `uvx 'repomatic==9.0.0' cloudflare-workers --create` from a `wrangler login` session. Then mint the per-Worker token and store it as `CLOUDFLARE_API_TOKEN`.
3. [ ] Merge, and follow the Docs run until it deploys the Worker.
4. [ ] Delete the Pages project with `wrangler pages project delete {project}`.
5. [ ] Run `uvx 'repomatic==9.0.0' cloudflare-workers --attach-domain {domain}`. Delete the leftover `CNAME` first if step 5 of `repomatic.net` showed that the API cannot replace it.
6. [ ] Check the home page, a deep page, a legacy `.html` link, a legacy `github.io` link, a missing page and one `_redirects` rule. Then run `lint-repo`.
7. [ ] Revoke the old Pages token.

The sites, in this order:

- [ ] `inframac.run`: the runbook alone.
- [ ] `mpm.run`: the runbook. Then check that a legacy `/page.html` link reaches `/page/` on the `dirhtml` tree. If it gets a 404, `--deploy` must add for a `dirhtml` build the rules `/index.html / 301`, `/*/index.html /:splat/ 301` and `/*.html /:splat/ 301`, in that order, through `_merge_redirects()` of `repomatic/cloudflare/r2.py`. Ship that in a `9.0.x` release. Update `/Users/kde/code/meta-package-manager/docs/infrastructure.md`.
- [ ] `mpm.run/app/`: in step 1, also set `site.path-prefix = "app"`. Before step 5, delete the `mpm-app-router` Worker (`wrangler delete --name mpm-app-router`), which holds the routes. In step 5, `--attach-domain mpm.run` adds the routes. Then check that `/app` reaches `/app/`, a deep page and a missing page answer under `/app/`, and `https://mpm.run/` still serves the documentation of meta-package-manager. Delete `/Users/kde/code/mpm-app/cloudflare/app-router.js`, and update `/Users/kde/code/mpm-app/docs/conf.py`, which names `pages.dev`.
- [ ] `kevin.deldycke.com`: the blog's own workflow deploys, so steps 1 and 3 change.
  - In `/Users/kde/code/blog/.github/workflows/deploy.yaml`:
    - Pin `repomatic==9.0.0` in the offload step.
    - Replace the publish command with `cloudflare-workers --deploy ./output`.
    - Remove `wrangler.toml` from `paths:`.
    - Drop `CLOUDFLARE_ACCOUNT_ID` unless step 5 of `repomatic.net` needed it.
    - Rewrite the comments that name Pages.
  - Delete `/Users/kde/code/blog/wrangler.toml`.
  - Edit `[tool.repomatic]` and its comments in `/Users/kde/code/blog/pyproject.toml`.
  - Update `/Users/kde/code/blog/docs/infrastructure.md`, `/Users/kde/code/blog/docs/dns.md` and `/Users/kde/code/blog/pelican_patches.py`, which name `pages.dev`.
  - Check one file the R2 offload moved.

### 8. Cleanup

- [ ] Check that no Pages project remains on the account.
- [ ] Delete the memory `/Users/kde/.claude/projects/-Users-kde-code-repomatic/memory/reference_wrangler_pages_agent_redirect.md` and its line in `MEMORY.md`.
- [ ] Delete this file.

## Verification

- [x] `uv run pytest`: run the whole suite, since config fields change.
- [x] `repomatic run ty`, plus `ruff` and `mdformat` through `repomatic run {tool} --verify` on the changed files.
- [x] A docs build with `--fail-on-warning`.
- [ ] `uv run repomatic cloudflare-workers --deploy ./docs/_build --dry-run` on a local build: wrangler accepts the generated config.
- [ ] After each push, `repomatic ci-status --wait`.
- [ ] The checks of step 5 for `repomatic.net`, and step 6 of the runbook for every other site.

## Sources

- https://developers.cloudflare.com/workers/static-assets/migration-guides/migrate-from-pages/
- https://developers.cloudflare.com/workers/authorization/workers/
- https://developers.cloudflare.com/workers/configuration/routing/custom-domains/
- https://developers.cloudflare.com/workers/static-assets/routing/advanced/html-handling/
- https://developers.cloudflare.com/workers/static-assets/redirects/
- https://developers.cloudflare.com/workers/platform/limits/
- https://github.com/cloudflare/workers-sdk/blob/main/packages/workers-shared/utils/configuration/constants.ts
- https://dev.to/howardzlh/wrangler-authentication-error-10000-with-a-per-worker-api-token-3416
- https://cogley.jp/articles/cloudflare-pages-to-workers-migration
