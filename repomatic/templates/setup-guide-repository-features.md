---
args: [repo_url, repo_slug]
footer: false
---

Turn off wikis, projects and discussions, and delete each head branch once its pull request merges. Documentation lives in the repository, and conversations go to issues.

```shell
gh api --method PATCH --silent repos/$repo_slug --field has_wiki=false --field has_projects=false --field has_discussions=false --field delete_branch_on_merge=true
```

Or by hand: **[Settings → General]($repo_url/settings)** → **Features** → uncheck **Wikis**, **Projects** and **Discussions**, then **Pull Requests** → check **Automatically delete head branches**.
