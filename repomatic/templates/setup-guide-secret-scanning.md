---
args: [repo_url, repo_slug]
footer: false
---

Have GitHub block a push that holds a supported secret, and report a secret already committed.

```shell
gh api --method PATCH --silent repos/$repo_slug --field 'security_and_analysis[secret_scanning][status]=enabled' --field 'security_and_analysis[secret_scanning_push_protection][status]=enabled'
```

Or by hand: **[Settings → Advanced Security]($repo_url/settings/security_analysis)** → **Secret Protection** → **Enable**, then switch **Push protection** to **On**.
