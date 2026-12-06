---
args: [repo_url, repo_slug]
footer: false
---

Enable vulnerability alerts so `fix-vulnerable-deps` can read them, and disable automated security fixes so Dependabot stops opening duplicate PRs:

1. Run both calls:

   ```shell
   gh api repos/$repo_slug/vulnerability-alerts --method PUT
   gh api repos/$repo_slug/automated-security-fixes --method DELETE
   ```

2. Turn off **Grouped security updates** at **[Settings → Advanced Security → Dependabot]($repo_url/settings/security_analysis)**. No API reaches this setting.

3. Remove what repomatic covers from `.github/dependabot.yml`, if the repository has that file: it turns on **Dependabot version updates**, and `sync-uv-lock`, `sync-workflow-pins` and `sync-action-pins` cover dependency updates. The `sync-repomatic` job deletes the file when repomatic covers every ecosystem it lists. Otherwise, remove by hand the entries that the `lint-repo` job names.
