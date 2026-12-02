---
args: [repo_url, repo_slug]
footer: false
---

Let only collaborators open a pull request, so outsiders suggest links through the `new-link` issue form instead. The pull requests already open stay readable.

```shell
gh api --method PATCH --silent repos/$repo_slug --field pull_request_creation_policy=collaborators_only
```

Or by hand: **[Settings → General]($repo_url/settings)** → **Pull requests** → **Collaborators only**.
