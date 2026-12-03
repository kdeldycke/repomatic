---
args: [repo_url]
footer: false
---

Keep comments in issues, and let a merged pull request close the issues it links. No API reaches either setting, so this step never shows as done:

- **[Settings → General]($repo_url/settings)** → **Commits** → uncheck **Allow comments on individual commits**.
- **[Settings → General]($repo_url/settings)** → **Issues** → check **Auto-close issues with merged linked pull requests**.
