---
args: [repo_name, repo_slug, token_name]
footer: false
---

`[tool.repomatic] site.deploy` is `cloudflare-workers`, so the site ships as a Cloudflare Worker with static assets. The Worker and the token are both required: without either, the deploy fails.

1. Create the Worker, named `$repo_name`, from a terminal logged in with `wrangler login`:

   ```shell
   repomatic cloudflare-workers --create
   ```

   Creating a Worker needs product-level rights, so the command runs from that session and not from the CI token.

2. Create the account-owned API token from the account's **[token list](https://dash.cloudflare.com/?to=/:account/api-tokens)**, with these values:

   | Field                | Value                                                                      |
   | :------------------- | :------------------------------------------------------------------------- |
   | **Token name**       | `$token_name`                                                              |
   | **Permissions**      | **Specified Workers** → `$repo_name`, then **Individual Workers** → Editor |
   | **Token expiration** | 1 year                                                                     |

   No link can pre-fill this token: a Cloudflare template URL requires a permission, and a per-Worker role is picked in the form only. The token reaches one Worker alone. If a deploy fails on it, retry once, then fall back to the **[pre-filled account-wide form](https://dash.cloudflare.com/?to=/:account/api-tokens&permissionGroupKeys=%5B%7B%22key%22%3A%22workers_scripts%22%2C%22type%22%3A%22edit%22%7D%5D&name=$token_name)**, which selects Workers Scripts → Edit for the whole account.

3. Store the token as a repository secret:

   ```shell
   gh secret set CLOUDFLARE_API_TOKEN --repo $repo_slug
   ```

> ℹ️ **Note**: the account resolves from the token at run time. When the token cannot name it, set the `CLOUDFLARE_ACCOUNT_ID` repository variable instead.

> ⚠️ **Warning**: If this site moved from GitHub Pages, leave GitHub Pages enabled, or every old link breaks: see [Leaving GitHub Pages behind](https://repomatic.net/cloudflare#leaving-github-pages-behind-urls-intact).
