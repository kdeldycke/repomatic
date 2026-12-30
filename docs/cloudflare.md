# {octicon}`cloud` Cloudflare Workers

Setting `[tool.repomatic] site.deploy = "cloudflare-workers"` publishes a repository's built site to a [Cloudflare Worker](https://developers.cloudflare.com/workers/) that serves the tree as [static assets](https://developers.cloudflare.com/workers/static-assets/). Cloudflare adds every new hosting feature to Workers only; Pages keeps working but receives none of them, which is why this lane targets Workers. The reason to choose it is the edge rather than the upload: a custom domain on a Worker carries its own certificate, so a zone's apex can stay proxied, which is what a `_redirects` file, a real `404.html` and any edge rule on the apex all depend on. This page is the operating manual for that hosting model: how a deploy works, how the credential is scoped and rotated, why Cloudflare never builds the site, how to move a site off Cloudflare Pages, where files over the size limit go, and how the `_redirects` engine really reads its file.

Everything here was learned by operating real sites, the expensive way where noted. The negative results are kept on purpose: an endpoint that refuses a token type or a setting that looked alarming and was not are exactly the findings most likely to be rediscovered at full price.

## From a repository to a published site

The whole path, given nothing but a domain in a Cloudflare account and a repository currently publishing to GitHub Pages. Six steps, and the order matters: the site has to serve before anything is pointed at it.

1. **Create the Worker**, named after `site.cloudflare-worker`, else after the repository name in lowercase, with a dash for each run of other characters than letters and digits. Nothing else creates it for you. Creating a Worker needs product-level rights, so run it from a terminal logged in with `wrangler login`, not from the CI token:

   ```shell
   repomatic cloudflare-workers --create
   ```

   It deploys a one-page placeholder as the Worker's first version, and nothing else creates the Worker. The placeholder is unreachable: the generated config keeps `workers_dev` off, so no `*.workers.dev` hostname answers while it holds nothing but that page. The first CI deploy replaces the version within minutes.

2. **Mint the deploy token** and store it. A per-Worker Editor role, account-owned, with an expiry: see [the token](#the-token). One secret is enough, since the account resolves from it.

   ```shell
   gh secret set CLOUDFLARE_API_TOKEN --repo {owner}/{repo}
   ```

3. **Name the target** in `pyproject.toml`, and push. The Docs workflow's Cloudflare job takes over from the GitHub Pages one, which stops running:

   ```toml
   [tool.repomatic]
   site.deploy = "cloudflare-workers"
   ```

   That job builds the tree, then runs `repomatic cloudflare-workers --deploy ./docs/_build`. The command generates the whole Wrangler config on each run: the assets directory, the pinned compatibility date, and the settings that make an assets-only Worker behave like the Pages project it replaces. Nothing of the deploy lives in the repository, and nothing lives server-side either, so there is no state to drift and no `wrangler.toml` to lie in a checkout for years. Two platform limits bound the upload: 25 MiB per file (see [files over 25 MiB](#files-over-25-mib)), and 20,000 files per version (100,000 on a paid plan).

4. **Attach the domain**, once that deploy is green. Without `site.path-prefix`, this makes the domain a custom domain of the Worker; Cloudflare writes its DNS record and issues its certificate itself. It refuses a hostname that still holds an `A`, `AAAA` or `CNAME` record created in the zone (code `100117`), so delete that record first. A change to a route or a custom domain needs zone rights, so run it from the same `wrangler login` session:

   ```shell
   repomatic cloudflare-workers --attach-domain {domain}
   ```

   It is idempotent, and a re-run reports what it finds. Then turn on **Always Use HTTPS** in the *SSL/TLS → Edge Certificates* settings of the zone, if it is off: a custom domain of a Worker answers plain HTTP with the page itself, not with a redirect.

5. **Tell Sphinx where it now lives**, so every page carries a canonical URL naming the new host:

   ```python
   html_baseurl = "https://{domain}"
   ```

6. **Keep the old URLs alive**, the step with no visible symptom if skipped, since the old host goes on serving a frozen copy rather than failing:

   ```shell
   gh api --method PUT repos/{owner}/{repo}/pages --field cname={domain}
   ```

   See [leaving GitHub Pages behind](#leaving-github-pages-behind-urls-intact) for what that buys and what must not be undone afterwards.

## The URL shape changes underneath you

Workers static assets strip `.html` under the stock `auto-trailing-slash` handling. A page built as `security.html` is served at `/security`, and a request for `/security.html` gets a `307` to it, where Pages sent a permanent `308`. A `307` is a temporary redirect, and Workers send it with no `Cache-Control` header, so no cache stores it. `/dir` gets a `307` to `/dir/`. Nothing is configured and no `_redirects` rule is involved: it is how the host serves assets.

Every absolute self-link written against the old host has an extra hop in it now, so links are worth rewriting extensionless rather than merely re-hosted, and links written that way are one hop even from the old `github.io` address.

## The token

One secret, `CLOUDFLARE_API_TOKEN`, holding exactly one role: **Individual Workers → Editor**, in a policy scoped to **Specified Workers** → the site's Worker. Nothing else.

That is the narrowest credential the product sells. Unlike Pages, whose only deploy permission was account-wide, a Workers role can sit on one Worker, so a leaked deploy token for one site can no longer edit every other site on the account. Two limits stay, both checked against Cloudflare's documentation on 2026-12-07: a per-Worker role applies only to a Worker that already exists (creating one needs the product-level Admin role, which is why `--create` runs from `wrangler login`), and it reaches no custom domain and no route, which the attach step sets once with a credential that can.

The account resolves from the token at run time. A token holding nothing but a per-Worker role usually still enumerates its own account through `GET /accounts`; when it cannot, the `CLOUDFLARE_ACCOUNT_ID` repository variable names the account, which is not a credential and fits a variable. A credential seeing several accounts resolves by which one owns the Worker, and fails rather than guessing when that question has no single answer. Not storing the identifier anywhere is deliberate: it is a stable value visible in every dashboard URL, and deriving it at run time keeps it out of the secrets list and out of a public tree without costing anything.

Create it account-owned, from the account's [token list](https://dash.cloudflare.com/?to=/:account/api-tokens). No link can pre-fill this token: a Cloudflare [template URL](https://developers.cloudflare.com/fundamentals/api/how-to/account-owned-token-template/) requires a permission, and a per-Worker role is picked in the form, never in the URL, so a link that carries only a name fills in nothing. Set all three values by hand: a name carrying the month (like `my-project-deploy-2026-12`), the role (scope **Specified Workers** → the site's Worker, then **Individual Workers** → Editor) and the one-year TTL. The **Individual Workers** row is in the **Developer Platform** group. Do not pick the **Specified Domains** scope: it selects a zone, and its **Developer Platform** group holds only *Cloud Connector* and *Workers Routes*. A permission ticked under the default **Entire Account** scope stays in the policy when the scope changes, listed under *Other selected permissions*: untick it there, and check that the review lists *Individual Workers Editor* alone. Avoid the tokens under **My Profile → API Tokens**: those are user-owned, die with the user, and their manual creation form defaults its permission dropdown to *User*, where the Workers roles do not even appear.

If a per-Worker token ever fails a deploy with error `10000` on a metadata read, retry once before changing anything: Cloudflare staff confirmed that failure was theirs and fixed it (2026-09). If it keeps failing, fall back to account-wide **Workers Scripts → Edit**, which reaches no more than the Pages permission it replaces: the [pre-filled form](https://dash.cloudflare.com/?to=/:account/api-tokens&permissionGroupKeys=%5B%7B%22key%22%3A%22workers_scripts%22%2C%22type%22%3A%22edit%22%7D%5D&name=my-project-deploy-2026-12) arrives with that permission already selected.

One trap is worth writing down because it looks exactly like a broken credential. `GET /user/tokens/verify` is user-scoped, so an account-owned token (the `cfat_` prefix) answers **HTTP 401 "Invalid API Token"** there while every Worker call succeeds. A verify step is therefore the wrong thing to gate a script on: prove the credential against the Worker it is meant to touch instead, which is what every deploy does implicitly.

Cloudflare sends no expiry warning for API tokens, so the deploy does: each run reads the token's expiry and emits a warning annotation a month ahead, and the Docs workflow's monthly run turns a lapsed token into a red run and an email. A run that cannot read the expiry warns too, naming what each verify endpoint answered.

### Rotating the token

Create the replacement before revoking the incumbent, so no window exists where a push cannot deploy.

1. Create the new token as above, with a fresh one-year TTL and a name carrying the new date.
2. Update the secret, and paste the token at the hidden prompt that the command opens, so the value enters no shell history and no terminal transcript:
   ```shell
   gh secret set CLOUDFLARE_API_TOKEN --repo {owner}/{repo}
   ```
3. Verify with a real run before revoking anything: dispatch the Docs workflow and watch the deploy step complete. A too-narrow scope fails there, and the previous version keeps serving.
4. Only then delete the old token.

## Cloudflare never builds the site

The Docs workflow builds the tree on a GitHub runner and uploads the result. Cloudflare receives static files only, and needs no access to the repository. Cloudflare's own CI, [Workers Builds](https://developers.cloudflare.com/workers/ci-cd/builds/), could clone the repository and build the same Worker. This lane does not use it, because the move costs more than it saves. For a public repository, against the free plan of Workers Builds as Cloudflare documents it (checked 2026-12-23):

|                                     | GitHub Actions                                        | Workers Builds, free plan                                                                                   |
| :---------------------------------- | :---------------------------------------------------- | :---------------------------------------------------------------------------------------------------------- |
| Monthly quota                       | None for a public repository                          | 3,000 build minutes                                                                                         |
| CPU                                 | 4 vCPU on `ubuntu-26.04`                              | 2 vCPU                                                                                                      |
| Builds at once                      | 20 jobs per account on GitHub Free                    | 1 per account                                                                                               |
| Time limit                          | 6 hours, capped at 30 minutes by the job              | 20 minutes                                                                                                  |
| System packages                     | Any, through `sudo apt-get`                           | The documented list only                                                                                    |
| Tool versions                       | Pinned in the workflow, moved by `sync-workflow-pins` | Set by the image, like uv `0.13.4`, and moved to each new minor release                                     |
| Cloudflare access to the repository | None                                                  | A GitHub App with write access to `contents`, `administration`, `pull_requests`, `checks` and `deployments` |
| Deploy token                        | Account-owned, edits one Worker                       | User-owned, and by default edits every Worker, KV namespace, R2 bucket and zone route of the account        |

The move saves no build time either. On this site's own deploy job, `sphinx-build` takes 222 s of 262 s, with Sphinx `9.2.0` and Python `3.14.4` on `ubuntu-26.04`. Checkout, uv and apt take 13 s, and the upload 24 s. Only the build could get faster, and the free plan runs it on half the CPUs. Five sites on one account ran 456 deploys in 30 days, for 1,150 job minutes, plus about 100 runs that a newer push cancelled. Their median wait for a runner stayed under 40 s. On the free plan, each of these builds waits for the one build slot of the account.

The image also changes what a build produces. A build runs without root, as an open pull request to Cloudflare's documentation states ([cloudflare/cloudflare-docs#36215](https://github.com/cloudflare/cloudflare-docs/pull/36215)), and the documented package list holds neither `mandoc` nor `groff`. Without them, the man page hook of click-extra logs a notice at info level and skips the HTML pages: `--fail-on-warning` stays green, and every link to a `man/*.html` page is dead. A tool outside the image, like the Rust toolchain of a `cargo install`, comes from a `curl | sh` script with no pin and no cooldown.

Workers Builds keeps its settings in Cloudflare: the build command, the paths that start a build, and the `UV_EXCLUDE_NEWER` window. No `repomatic init` run and no `sync-workflow-pins` job reaches them, so they can drift from the repository. This lane has no such state: the deploy command generates its whole config on each run. The [Builds API](https://developers.cloudflare.com/workers/ci-cd/builds/api-reference/) could sync the settings, but it takes user-owned tokens only, and only the dashboard installs the GitHub App.

Workers Builds runs the build and the deploy in one container, as this lane runs them in one job. So in both cases, a compromised build dependency can use the deploy token. With this lane, it reaches one Worker. With the default token of Workers Builds, it reaches the whole account.

Workers Builds has one feature that this lane lacks: a preview of each branch, with its link posted on the pull request. The choice can change later: a Worker connects to a repository at any time, from the **Builds** tab of its settings. A Pages project made by Direct Upload [never can](https://developers.cloudflare.com/pages/get-started/direct-upload/). Check the table against Cloudflare's documentation before you reopen the question.

## Moving a site from Cloudflare Pages

The runbook, run from the site's checkout. No upgrade pull request opens for such a site: `repomatic` `9.0.0` rejects `site.deploy = "cloudflare-pages"`, and the releases before it reject `cloudflare-workers`. So the config edit of step 1 and the pin move of step 3 go in one commit. Until that commit, the `sync-repomatic` job of the site fails on every push, once the release clears the cooldown. The CLI comes from the release being adopted, and the site can be down for a couple of hours: these are low-traffic documentation sites.

1. Edit the config: set `site.deploy = "cloudflare-workers"`, rename `site.cloudflare-project` to `site.cloudflare-worker`, and delete `site.cloudflare-compatibility-date` and `site.cloudflare-placement`, which the generated config replaces. Do not push this edit alone: the workflows of the site still run the release that rejects it.

2. From a `wrangler login` session, create the Worker:

   ```shell
   repomatic cloudflare-workers --create
   ```

   Cloudflare accepts the name while the Pages project still holds it: a name is per-product, not account-global.

   Then give the deploy token its new role. The short route edits the old *Cloudflare Pages → Edit* token in place, in the account's token list: delete its Pages policy, and add the role of [the token](#the-token). The secret keeps its value, so nothing is stored again, and step 9 has nothing to revoke. A new token takes `gh secret set CLOUDFLARE_API_TOKEN --repo {owner}/{repo}` instead.

3. Move the pin by hand, with `init` of the release being adopted, `{version}`:

   ```shell
   uvx --exclude-newer '{minimum-release-age}' --exclude-newer-package repomatic=P0D 'repomatic=={version}' init --no-cooldown
   ```

   Then run `lint-repo` of the same release. Pages runs the patterns of `_redirects` in the order of the file, and a Worker in the byte order of their sources, so a rule that works today can lose its addresses to another one: see [the probing order](#the-redirects-engine-as-it-actually-is). Rewrite each rule that the check names, since these addresses change their destination at step 6.

   Commit its changes together with the config edit of step 1, and push. Let the Docs run deploy the Worker. The Worker now serves the site at no public hostname yet. A Docs run that deploys before step 2 fails with `No access to the specified resource` on `…/workers/scripts/{worker}/deployments`. Rerun its failed jobs once step 2 is done: `gh run rerun {run-id} --failed --repo {owner}/{repo}`.

4. Empty the Pages project through the API, while it still serves the site. Cloudflare refuses to delete a project that holds more than 100 deployments (code `8000076`). Any credential holding *Cloudflare Pages → Edit* works, like the OAuth token of `wrangler login` ({func}`~repomatic.cloudflare.api.wrangler_config_paths` says where it lives), which expires an hour after the wrangler command that last refreshed it, like `wrangler whoami`. Every path below starts with `/accounts/{account_id}/pages/projects/{project}`:

   1. `GET` the project, and keep its `canonical_deployment.id`: the production deployment.
   2. `GET …/deployments?per_page=25`, then `DELETE …/deployments/{id}?force=true` for each one but production. Repeat until production is the last one. The [known issues](https://developers.cloudflare.com/pages/platform/known-issues/) page of Cloudflare holds scripts for this loop.

5. Take the domain from Pages, in the order that [Cloudflare documents](https://developers.cloudflare.com/workers/static-assets/migration-guides/migrate-from-pages/). The site is down from the first deletion until step 6, so run both deletions and step 6 without a pause:

   1. Delete the record that the Pages setup left on the hostname, a proxied `CNAME` to `{project}.pages.dev`, in the DNS settings of the zone. The attach cannot replace it: Cloudflare refuses with code `100117` whatever the override flags ask, and a `wrangler login` session has no right on DNS records.
   2. `DELETE …/domains/{domain}` for each custom domain that `GET …/domains` lists. While the record still exists, this call takes the site down with `403` and `error code: 1014`.

6. Attach the domain from the `wrangler login` session, since the deploy token cannot change a custom domain: `repomatic cloudflare-workers --attach-domain {domain}`. The edge serves the Worker within about 2 minutes. Do not open the site before that: a resolver that looked up the missing record can repeat that answer for 30 minutes. To follow the switch, ask a name server of the zone, with `dig @{name-server} {domain}`.

7. Turn on **Always Use HTTPS** for the zone, on the **Edge Certificates** page of **SSL/TLS**, if it is off. Without it, the custom domain of a Worker answers plain HTTP with the page itself.

8. Check the URLs that must survive: the home page over `http://` (it must redirect to HTTPS), a deep page, a legacy `.html` link, a legacy `github.io` link, a missing page (it must serve `404.html` with status `404`), and one `_redirects` rule each. Then run `lint-repo`. A probe on Python's `urllib` must send its own `User-Agent`: Cloudflare answers the default one with `403` and `error code: 1010`, and serves the page to the agents of `curl` and `repomatic`.

9. Once every check passes, delete the Pages project with a `DELETE` on its path: until then, it is the way back. Cloudflare refuses while the project holds a custom domain (code `8000028`). Then revoke the old *Cloudflare Pages → Edit* token, unless step 2 edited it in place.

A site under `site.path-prefix` deviates twice. It skips step 5, since the record and the domain of its host belong to the site at the root. And before step 6, it deletes the Worker that holds the routes of the prefix, because `--attach-domain` stops with a message naming it otherwise. The attach then adds the routes `{domain}/{prefix}/*` and `{domain}/{prefix}` to the site's own Worker, which serves the prefix the nest step moved the tree into. The site can move before the root of its host does. When the root moves, the prefix goes down with it, since a route needs a record on the host.

A site deployed by its own workflow, not by the Docs workflow, takes another: its deploy command in that workflow changes from `wrangler pages deploy` to `repomatic cloudflare-workers --deploy`, any committed `wrangler.toml` is deleted, and the `repomatic` the workflow calls is repinned to the release that carries the Workers lane, in the commit of step 3.

A site that counts its visits with the [Web Analytics of its Pages project](https://developers.cloudflare.com/pages/how-to/web-analytics/) counts none from step 5 on. The Worker serves the pages without the script that Pages adds to them, and the entry of the project accepts the hostnames of the project alone, with no field to change them. After step 6, [add the domain as a new site](https://developers.cloudflare.com/web-analytics/get-started/), put its script in the pages, and deploy. The earlier visits stay in the old entry.

Once every site of the account has moved, `wrangler pages project list` answers empty: that is the end state, and the last old *Cloudflare Pages → Edit* token is revoked with it.

## Files over 25 MiB

Workers static assets reject any file over 25 MiB, and `wrangler` fails the whole deploy on the first one it meets. So before the upload, the deploy job runs `repomatic cloudflare-r2 --offload` on the built tree, which does one of two things with each such file:

- With an R2 bucket declared, it uploads the file to the bucket. Then it adds a rule to the built `_redirects` that sends the file's old path there. The site's sources and links do not change.
- Without a bucket, or when the file cannot move, it deletes the file from the tree and emits an error annotation that names the file and the reason, with a pointer to this section when the bucket or its keys are missing. Everything else still publishes, then the job fails: the dropped file's links are dead, and a green run would hide that.

Each file gets a row in a summary table, which `--output` writes to a file: the Docs workflow sends it to the run's step summary. `lint-repo` also warns about a tracked file over the limit when no bucket is declared, before a deploy drops it. Once a bucket is declared, `lint-repo` and the setup guide issue both report whether its two upload secrets exist.

### Setting up the bucket

1. **Declare the bucket and the host that serves it**, in `pyproject.toml`. The host must be a custom domain on a zone of the same Cloudflare account:

   ```toml
   [tool.repomatic]
   site.cloudflare-r2-bucket = "my-site-files"
   site.cloudflare-r2-domain = "files.example.com"
   ```

2. **Create the bucket and attach the domain**, from a machine logged in with `wrangler login`:

   ```shell
   repomatic cloudflare-r2 --create
   ```

   It creates the bucket if it is missing, attaches the domain with TLS 1.2 at least (R2 accepts 1.0 by default), and turns the bucket's `r2.dev` URL off. It is idempotent: a re-run brings an existing bucket to the same state. The `wrangler login` session needs two scopes. `workers:write` covers R2, although no OAuth scope has R2 in its name, and `zone:read` finds the domain's zone. Later, `repomatic cloudflare-r2 --check` compares the live bucket against the declaration, and changes nothing.

3. **Create the upload key pair and store it.** Create an account API token in the [R2 account token form](https://dash.cloudflare.com/?to=/:account/r2/api-tokens/create&type=account), with the **Object Read & Write** permission, limited to the one bucket. In the generic account token form, that permission is **Workers R2 Storage Bucket Item Write**, scoped to the bucket under **R2 Buckets**. Name and expire it like [the deploy token](#the-token): a name carrying the date (like `my-project-r2-2026-09`) and a one-year TTL. Store the token's two S3 values, the Access Key ID and the Secret Access Key.

   ```shell
   gh secret set CLOUDFLARE_R2_ACCESS_KEY_ID --repo {owner}/{repo}
   gh secret set CLOUDFLARE_R2_SECRET_ACCESS_KEY --repo {owner}/{repo}
   ```

The next deploy moves every oversized file to the bucket.

### Why a key pair, and why redirects

Cloudflare can limit an R2 credential to one bucket on the S3 API only. Its REST API needs **Workers R2 Storage Write**, which reaches every bucket on the account, and CI keeps a credential for a year. So the offload uploads through the S3 API, with the bucket-scoped key pair. The S3 endpoint embeds the account ID, which resolves from `CLOUDFLARE_API_TOKEN` like everywhere else on this page. The request signer is AWS Signature Version 4 on the Python standard library, tested against AWS's published vectors.

Each object lives at `{sha256}/{filename}`. A key that exists already holds the same bytes, so a re-run uploads nothing, one deploy cannot overwrite what another version serves, and every object carries an `immutable` cache header. For the same reason, the generated redirects use status `302`: the target changes each time the file changes, and a cached `301` would keep sending browsers to the old bytes.

A redirect needs no knowledge of the markup that links to the file, so the same step serves a Sphinx, a Pelican or a hand-built site. `_redirects` cannot proxy another host, because its status `200` only rewrites a relative path. Worker code could, but it would run on every request of an otherwise static site.

Three limits remain:

- HTML pages stay in the tree, and the deploy drops an oversized one: served from the bucket's host, its relative links would break.
- One S3 upload takes 5 MiB short of 5 GiB. A bigger file needs a multipart upload by hand, and an absolute link.
- Nothing is ever deleted from the bucket. `wrangler rollback` can bring an old version of the site back, and that version still redirects to the objects it knew.

## Serving the site under a path prefix

A site can share its host with another one: `https://example.com/app/` comes from one Worker, and the rest of `example.com` from another. The site's own Worker carries the route `example.com/app/*`, which forwards each request under the prefix at the same path. For that to work, the Worker must serve its pages under `/app/` itself. Declare the folder:

```toml
[tool.repomatic]
site.deploy = "cloudflare-workers"
site.path-prefix = "app"
```

Before the offload and the upload, the deploy job runs `repomatic cloudflare-workers --nest` on the built tree. The command moves the whole tree into the `app` folder. Then it moves `_redirects` and `_headers` back to the root of the upload, the only place the static-assets engine reads them. Each path in them moves under the prefix, so write both files as if the site had its host to itself. An absolute URL stays as written. When the longer paths push a rule over the 2000 characters a line can hold, the command stops before it moves anything.

Workers on routes run before the Worker a custom domain points at, so the route answers exactly the paths of the prefix and nothing else: `example.com/` keeps serving whichever Worker holds the root of the host.

Other parts of the site change with the prefix:

- The assets server answers a missing path with the nearest `404.html` up the tree. Under `/app/`, that is the `404.html` of the site. Write its links from the root of the host, prefix included, since it answers at every depth. A path outside the prefix gets a plain `404`: the root of the Worker has no `404.html` to serve.
- Set `html_baseurl` to the full address, like `https://example.com/app/`, for the canonical links and the sitemap.
- A crawler reads `robots.txt` at the root of the host only, so a copy under `/app/` has no effect. Put its rules in the site that serves the root.
- The custom domain stays on the Worker that serves the root of the host. This Worker needs none: with `workers_dev` off, it answers on no hostname but the routes, and a missing route reads as a `404` at the edge.
- A GitHub Pages custom domain sends `<owner>.github.io/<repo>/page` to `<domain>/page`, without the prefix, so it cannot keep the old URLs of such a site. `lint-repo` skips its [redirect check](#leaving-github-pages-behind-urls-intact) for it.

Only the Cloudflare deploy job nests the tree, so the configuration refuses a prefix with `site.deploy = "github-pages"`.

## The redirects engine, as it actually is

Cloudflare's [documentation](https://developers.cloudflare.com/workers/static-assets/redirects/) describes the `_redirects` file format. The behaviour that decides whether rules *exist* is only in the implementation: `parseRedirects.ts`, `constructConfiguration.ts` and `rules-engine.ts` in [cloudflare/workers-sdk](https://github.com/cloudflare/workers-sdk), the code wrangler and Miniflare bundle. {mod}`repomatic.cloudflare.redirects` is a faithful Python replica, transcribed 2026-08-10 and compared again on 2026-10-08 with [cloudflare/workers-sdk@6478d32](https://github.com/cloudflare/workers-sdk/commit/6478d32f66da0e95d9de79aa572bcacb23bd9a4b). `lint-repo` runs every committed `_redirects` file through it.

**The accounting.** A rule counts as *static* (budget: 2000) only while it appears **before the first rule containing `*` or `:placeholder`**. From that rule on, every line, however static it looks, burns the *dynamic* budget of 100. At rule 101 of that mixed stream the parser does not skip a line, it **stops reading the file**. Everything after is silently discarded: `wrangler deploy` prints nothing about it, and a dead redirect looks exactly like a URL nobody visits. One site interleaved statics and dynamics by theme and lost its last 18 rules for years this way. The fix is always the same reorder, all exact rules first, all pattern rules second.

**The probing order.** The runtime reads a map of exact sources first, then walks the other rules and takes the first match. The map holds only the exact rules **above the first dynamic rule**. The walk runs in the **byte order of the sources**, whatever their order in the file, because the deploy pipeline writes them as a JSON object with sorted keys. `*` and `:` sort before any letter. So `/fruits/*` answers ahead of `/fruits/pear/*`, even from the line below it, and the narrow rule never fires.

An exact rule below the first dynamic rule is one more rule of that walk. A pattern that matches its address usually sorts first, and the exact rule never fires. So the reorder is not neutral for such a rule: it is dead where it sits, and it starts to fire once it moves up.

Cloudflare documents the sort for [`_headers`](https://developers.cloudflare.com/workers/static-assets/headers/) only, and its redirects page says that the order of the lines matters. `wrangler dev` and Pages both follow that order, so a local run shows none of these losses. `lint-repo` names each rule that never fires, with the rule that answers in its place. It does not report two patterns that share only some of their addresses, like `/fruits/*` and `/*/ripe`. Two fixes work in any order: an exact rule above the patterns for each known address, or sources that share no address.

**The matching.** Sources compile to anchored regexes: `:name` becomes `[^/]+` (at least one character, never a slash, never empty), `*` becomes `.*` (may be empty), the whole source is wrapped `^…$`. Consequences: `/a` and `/a/` are different sources that never match each other, and a rule ending in `/*` also answers the bare trailing-slash URL through an empty splat, which is what keeps the oldest links alive on sites whose historical URLs all ended in a slash.

**Rules that parse and still cannot work.** A source with a second `*`, a `*` beside `:splat`, or a placeholder name used twice gives a regular expression with a duplicate group: the parser keeps the rule, and the runtime drops it when the expression fails to build. In a destination, the runtime replaces `:splat` and each `:name` the source captured, and nothing else: a name the source never captures, or a `*`, reaches the visitor as literal text. `lint-repo` fails on both. A destination that needs a literal colon before a letter, in a rule with a dynamic source, takes `%3A`.

**Parse details worth knowing.** Inline comments after a rule are stripped; duplicate sources are dropped silently, first one wins; statuses are limited to 200, 301, 302 (the default), 303, 307 and 308, where 200 proxies a relative path instead of redirecting; a rule whose relative destination ends in `/index` or `/index.html` is refused as an infinite loop with the engine's own `.html`-stripping; lines over 2000 characters are ignored. Cloudflare's redirects page states a 1,000-character limit per line, which disagrees with the code: the parser ignores only lines over 2,000, and the code is what runs.

**What the file cannot do.** The engine matches on **path only, never on host**. Host canonicalization (an apex or `www` variant redirecting to the canonical hostname) has to happen at the zone edge, in a Single Redirect rule, before the Worker sees the request: a `/*` rule in `_redirects` would fire on the canonical hostname too and redirect the site to itself forever. Account-level Bulk Redirects are the other neighbour, essentially static (no placeholders, no splats), and only worth splitting the inventory over if the dynamic budget ever actually tightens.

## Leaving GitHub Pages behind, URLs intact

A repository moving from `site.deploy = "github-pages"` to `cloudflare-workers` leaves every URL already published under `https://<owner>.github.io/<repo>/…` pointing at the old host: search indexes, other projects' readmes, years of issue comments, and the `[project.urls]` metadata frozen into every release already on PyPI. None of those can be rewritten, so the old host has to keep answering.

It does, for free, and the whole mechanism is one field. Set the repository's GitHub Pages **custom domain** to the new hostname, and GitHub answers `https://<owner>.github.io/<repo>/…` with a real `301` to `https://<domain>/…`, preserving the path. It applies to every path, including ones the site never had, so nothing needs enumerating: no stub files, no `sitemap.xml` to mine, no catch-all `404.html`, and nothing to keep in sync as the docs grow. Set it with `gh api --method PUT repos/{owner}/{repo}/pages --field cname=<domain>`, or in **Settings → Pages → Custom domain**.

GitHub issues that redirect even though the domain resolves to Cloudflare rather than to GitHub, because the response comes from the `*.github.io` hostname and its certificate; the custom domain is only ever named in the `Location` header. The Pages settings screen may still complain that the domain does not resolve to GitHub, or fail to provision a certificate for it. Both are cosmetic here: neither is on the path of the redirect.

That failed certificate has one visible consequence. GitHub cannot offer *Enforce HTTPS* for a domain it does not serve, so its `Location` names `http://`, and Cloudflare upgrades the request to HTTPS on the next hop instead. That hop needs **Always Use HTTPS** on for the zone: without it, a custom domain of a Worker serves the page over plain HTTP. A legacy link therefore lands in three redirects rather than one: `https://{owner}.github.io/{repo}/page.html` to `http://{domain}/page.html`, upgraded to HTTPS, then `307` to `/page` for the stripped extension. The first two hops are permanent `301`s. The `307` is temporary and uncached, so every visit through a legacy link pays it again. A link written the current way pays none of it, which is the argument for [rewriting them extensionless](#the-url-shape-changes-underneath-you) rather than leaving the redirect to absorb it.

Three things keep it working:

- **Leave GitHub Pages enabled.** Disabling it removes the redirect and every historical link dies at once. The last deployment's *content* stops being reachable the moment the custom domain is set, since every request to it redirects away, but the Pages site itself has to stay.
- **Let the deploy job stop.** With `site.deploy` naming Cloudflare, the GitHub Pages job is gated off, so the unreachable copy simply stops being rebuilt. That is the intended end state, not an oversight.
- **Point `html_baseurl` at the new domain** in `docs/conf.py`, so Sphinx emits `<link rel="canonical">` naming the host that now serves the page. A site with no `html_baseurl` emits no canonical tag at all, which is the one gap the redirect cannot cover.

A `sphinx.builder` switch from `html` to `dirhtml` can ride along without adding a single rule. The `auto-trailing-slash` handling resolves `/page.html`, at any depth, to the `page/index.html` that `dirhtml` writes and `307`s to `/page/` on its own, so an old `…github.io/<repo>/install.html` link lands on `<domain>/install/` through the same three redirects as above. None of them is anything you maintain.

What is left is the repository advertising the old host itself: the GitHub homepage field, `[project.urls]`, badges, and every absolute self-link in the docs and in the PR and issue templates that render into other repositories. `lint-repo` catches a half-finished job twice: its website check compares the homepage field against the declared documentation URL, and its Pages redirect check warns when `[project.urls]` still names the `github.io` host, GitHub Pages is disabled, or its custom domain is unset or names another host. Once traffic lives on Cloudflare, any *further* URL move is the [redirects engine's](#the-redirects-engine-as-it-actually-is) job: GitHub's redirect answers for the old host, `_redirects` for the new one, and neither can do the other's work.

## Headers and content types

The assets server guesses content types far better than its documentation suggests: mainstream and niche extensions alike arrive correctly typed without any rule. A `_headers` file should therefore type only the measured exceptions, each rule existing because a live response was observed wrong, not because it might be. The same principle catches the opposite mistake: a format with no registered media type is honestly `application/octet-stream`, and "fixing" it would be the regression.

A live Worker sends a text file with no charset, where Pages sent `charset=utf-8` (checked 2026-12-30). A Sphinx page names its charset in a `<meta>` tag, and a browser reads the styles and scripts of a page in the charset of that page. A Markdown, CSV or plain-text file opened on its own has no such help: without a rule like `Content-Type: text/markdown; charset=utf-8`, its accents can break. `wrangler dev` adds the charset by itself, so only a live response shows that one is missing.

A `/*` rule pinning `X-Content-Type-Options: nosniff` costs one line and makes the guarantee the site's own, so a host migration or a changed platform default cannot silently drop it. Workers static assets send the header on no response of their own (checked 2026-12-09), so this site ships the rule in its `_headers`.

Browser caching takes a rule too. Workers static assets send `Cache-Control: public, max-age=0, must-revalidate` with every file, so a browser asks the edge again about each style and script of every page. Pages let it keep them for 4 hours. A rule on their folder restores that: this site sends `public, max-age=14400, must-revalidate` for `/_static/*`. Sphinx puts a hash of the content in almost all of these URLs, so a change still reaches the reader at once. Leave the HTML pages out of the rule, so that a reader gets each deploy at once. The rule also applies to the `404` of a file missing from that folder, so a browser keeps that answer for 4 hours too. When two rules that match one file set the same header, the engine joins their values with a comma: match each file with one `Cache-Control` rule.

Like `_redirects`, the file matches on path only, and it only means anything once Cloudflare serves it: nothing in a build proves an edge header works, so a suite that fetches the live site is the only real check.

The engine reads both files from the root of the upload and serves neither: a request for `/_redirects` or `/_headers` answers `404` (checked 2026-12-21).

## Reading the audit log

**Manage account → Audit logs** answers "what is using this account". The **Actor Context** column is the one that matters:

| Actor Context             | Means                                               |
| ------------------------- | --------------------------------------------------- |
| `dash`                    | A human in a browser                                |
| `api`                     | Dashboard-driven API calls: `LOGIN`, `TOKEN_CREATE` |
| `api_token`               | A scoped API token                                  |
| *(empty)*, actor `system` | Cloudflare itself, mostly certificate renewal       |

Account-owned and user-owned tokens are distinguishable after the fact: an account-owned token logs actor `account` with an empty Actor Email, a user-owned one logs the owner's address. That is how a credential migration gets confirmed rather than assumed.

Certificate renewal is the noise to learn once and never investigate again. Cloudflare issues and renews the certificates for custom domains and Universal SSL entirely internally: it controls the DNS and the edge, so no API token is involved at any point. In the log this shows up several times a month as a repeating `Certificate pack created` / `Certificates ordered` / `Certificate pack deployed` cycle, each bracketed by DNS record create and delete pairs (the validation records Cloudflare writes to prove domain control and then cleans up). Every one of those entries has actor `system` and an empty Actor Context. It is not DNS drift and it is not anything of yours.

Two limits worth knowing before drawing conclusions from the log: it records **changes only**, so a credential that only ever reads leaves no trace however far back anyone looks, and reading it through the API needs `Account → Audit Logs → Read`, which deploy-scoped tokens deliberately do not carry.
